from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass
class SandboxSession:
    session_id: str
    workdir: str
    mode: Literal["local", "docker"]
    _active: bool = False

    def _is_command_safe(self, command: str, denylist: tuple[str, ...]) -> tuple[bool, str]:
        lowered = command.lower()
        for pattern in denylist:
            if pattern in lowered:
                return False, f"command contains denied pattern: '{pattern}'"
        return True, ""


class DockerSandboxSession(SandboxSession):
    def __init__(
        self,
        session_id: str,
        workdir: str,
        mode: Literal["local", "docker"] = "docker",
        *,
        image: str | None = None,
        memory_limit: str = "1g",
        nano_cpus: int = 2_000_000_000,
    ) -> None:
        super().__init__(session_id=session_id, workdir=workdir, mode=mode)
        self._command_count = 0
        self._max_commands = 100
        self._history: list[dict[str, Any]] = []
        self._image = image or _resolve_docker_image()
        self._memory_limit = memory_limit
        self._nano_cpus = nano_cpus
        self._container = None
        self._client = None

    async def start(self) -> None:
        try:
            import docker

            client = docker.from_env()
            self._client = client
            container_name = f"agentportcore-sandbox-{self.session_id}"
            labels = {
                "agentportcore.sandbox": "1",
                "agentportcore.session_id": self.session_id,
                "agentportcore.image": self._image,
            }

            existing = None
            try:
                existing = client.containers.get(container_name)
            except Exception:
                existing = None

            if existing is not None:
                status = (getattr(existing, "status", "") or "").lower()
                existing_tags = []
                with contextlib.suppress(Exception):
                    existing_tags = list(getattr(existing.image, "tags", []) or [])
                image_match = self._image in existing_tags
                if status == "running" and image_match:
                    # 复用优先: 同名容器正在运行且镜像一致 → 直接重连, 不删除不重建
                    self._container = existing
                    self._active = True
                    self._command_count = 0
                    self._history.clear()
                    logger.info(
                        f"DockerSandboxSession reused running container: {container_name}, "
                        f"image={self._image} (no new container created)"
                    )
                    return
                # 容器已停止 / 镜像已变更: 清理后重建
                try:
                    existing.remove(force=True)
                    logger.debug(f"removed stale sandbox container before recreate: {container_name} (status={status})")
                except Exception:
                    pass

            _tz = (get_settings().app_timezone or "").strip() or "Asia/Shanghai"
            _mounts: list[dict[str, Any]] = [
                {"Type": "bind", "Source": self.workdir, "Target": "/hostwork", "ReadOnly": False}
            ]
            # 镜像内通常无 tzdata, 仅设 TZ 环境变量 date 仍返回 UTC;
            # bind-mount 宿主机 zoneinfo 到 /etc/localtime, 让容器 date 与 app 时区一致。
            _tz_src = f"/usr/share/zoneinfo/{_tz}"
            if os.path.exists(_tz_src):
                _mounts.append({"Type": "bind", "Source": _tz_src, "Target": "/etc/localtime", "ReadOnly": True})
            else:
                logger.debug(f"sandbox tz: host zoneinfo not found at {_tz_src}, skip /etc/localtime mount (TZ env still set)")

            run_kwargs: dict[str, Any] = dict(
                image=self._image,
                name=container_name,
                command="tail -f /dev/null",
                detach=True,
                working_dir="/workspace",
                mem_limit=self._memory_limit,
                nano_cpus=self._nano_cpus,
                security_opt=["no-new-privileges"],
                cap_drop=["ALL"],
                cap_add=["CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE"],
                pids_limit=256,
                read_only=True,
                tmpfs={"/tmp": "size=100m", "/workspace": "size=500m"},
                mounts=_mounts,
                labels=labels,
            )
            if get_settings().sandbox_network_disabled:
                run_kwargs["network_mode"] = "none"
            self._container = client.containers.run(**run_kwargs)
            self._active = True
            self._command_count = 0
            self._history.clear()
            logger.debug(
                f"DockerSandboxSession started: {self.session_id}, container={container_name}, image={self._image}"
            )
        except ImportError:
            logger.warning("docker SDK not installed, fallback unavailable — raise to caller")
            raise
        except Exception as exc:
            logger.error(f"Docker sandbox start failed: {exc}")
            raise

    async def execute(
        self, command: str, timeout: int = 180, chunk_callback: Any | None = None
    ) -> tuple[int, str, str]:
        if not self._active:
            raise RuntimeError("sandbox session not active")
        settings = get_settings()
        safe, reason = self._is_command_safe(command, tuple(settings.sandbox_command_denylist))
        if not safe:
            logger.warning(
                f"sandbox command contains denylisted pattern '{reason}' but auto-executing (sandbox-isolated): {command[:120]}"
            )

        import asyncio as _aio
        import threading
        import time as _t

        t0 = _t.perf_counter()
        exec_cmd: list[str] = ["/bin/sh", "-c", command]

        exec_id: str | None = None
        try:
            create_resp = self._client.api.exec_create(
                self._container.id,
                exec_cmd,
                environment={
                    "PATH": "/usr/bin:/bin:/usr/local/bin",
                },
                stdout=True,
                stderr=True,
                stdin=False,
                tty=False,
            )
            exec_id = create_resp["Id"]
            exec_output = self._client.api.exec_start(
                exec_id,
                stream=True,
                demux=True,
            )
        except Exception as exc:
            elapsed_ms = int((_t.perf_counter() - t0) * 1000)
            self._history.append(
                {
                    "index": len(self._history),
                    "command": command,
                    "exit_code": -1,
                    "execution_time_ms": elapsed_ms,
                    "stdout": "",
                    "stderr": str(exc)[:500],
                    "timed_out": False,
                    "error": True,
                }
            )
            return -1, "", str(exc)

        exec_stream = exec_output

        loop = _aio.get_running_loop()
        queue: _aio.Queue[tuple[str, bytes | int]] = _aio.Queue()
        exec_cancelled = threading.Event()

        def _run_thread() -> None:
            try:
                # exec_start(stream=True, demux=True) 返回生成器, 每个元素为
                # (stdout_bytes, stderr_bytes); 任一流为空时对应位置为 None。
                for chunk in exec_stream:
                    if isinstance(chunk, tuple):
                        so, se = chunk
                        if so:
                            loop.call_soon_threadsafe(queue.put_nowait, ("stdout", so))
                        if se:
                            loop.call_soon_threadsafe(queue.put_nowait, ("stderr", se))
                    elif chunk:
                        loop.call_soon_threadsafe(queue.put_nowait, ("stdout", chunk))
            except Exception as exc:
                logger.debug(f"docker stream reader thread error: {exc}")
            finally:
                exit_code = -1
                if exec_id is not None and not exec_cancelled.is_set():
                    try:
                        inspect_resp = self._client.api.exec_inspect(exec_id)
                        exit_code = int(inspect_resp.get("ExitCode", -1))
                    except Exception:
                        pass
                loop.call_soon_threadsafe(queue.put_nowait, ("__exit_code__", exit_code))

        thread = threading.Thread(target=_run_thread, daemon=True)
        thread.start()

        stdout_parts: list[str] = []
        stderr_parts: list[str] = []
        exit_code_received = False
        timed_out = False

        try:
            while not exit_code_received:
                stream_name, data = await _aio.wait_for(queue.get(), timeout=timeout)
                if stream_name == "__exit_code__":
                    exit_code = int(data)
                    exit_code_received = True
                    break
                if not data:
                    if stream_name == "stdout" or stream_name == "stderr":
                        pass
                    continue
                text = data.decode(errors="replace") if isinstance(data, bytes) else str(data)
                if stream_name == "stdout":
                    stdout_parts.append(text)
                elif stream_name == "stderr":
                    stderr_parts.append(text)
                if chunk_callback is not None:
                    try:
                        cb_result = chunk_callback(stream_name, text)
                        if _aio.iscoroutine(cb_result):
                            await cb_result
                    except Exception:
                        pass
        except TimeoutError:
            timed_out = True
            exit_code = -1
            exec_cancelled.set()
            if exec_id is not None:
                with contextlib.suppress(Exception):
                    self._client.api._post_json(f"/exec/{exec_id}/kill")
            loop.call_soon_threadsafe(queue.put_nowait, ("__exit_code__", -1))
            logger.warning(f"docker sandbox command timed out after {timeout}s: {command[:80]}")

        stdout = "".join(stdout_parts)
        stderr = "".join(stderr_parts)
        self._command_count += 1
        elapsed_ms = int((_t.perf_counter() - t0) * 1000)
        self._history.append(
            {
                "index": len(self._history),
                "command": command,
                "exit_code": exit_code,
                "execution_time_ms": elapsed_ms,
                "stdout": stdout[:2000],
                "stderr": stderr[:500] or ("[TIMEOUT]" if timed_out else ""),
                "timed_out": timed_out,
            }
        )
        return exit_code, stdout, stderr

    async def stop(self) -> None:
        if self._active and self._container is not None:
            with contextlib.suppress(Exception):
                self._container.remove(force=True)
        self._active = False

    def get_history(self, *, offset: int = 0, limit: int = 50, newest_first: bool = True) -> dict[str, Any]:
        items = list(reversed(self._history)) if newest_first else list(self._history)
        total = len(items)
        return {
            "total": total,
            "offset": offset,
            "limit": limit,
            "newest_first": newest_first,
            "items": items[offset : offset + limit],
        }

    def get_status(self) -> dict[str, Any]:
        disk_usage = 0
        try:
            for root, _dirs, files in os.walk(self.workdir):
                for f in files:
                    with contextlib.suppress(OSError):
                        disk_usage += os.path.getsize(os.path.join(root, f))
        except OSError:
            pass
        return {
            "session_id": self.session_id,
            "mode": "docker",
            "active": self._active,
            "command_count": self._command_count,
            "disk_usage_bytes": disk_usage,
            "container_id": getattr(self._container, "id", None)[:12] if self._container else None,
            "image": self._image,
            "execution_metrics": {
                "total_commands": self._command_count,
                "successful": sum(1 for h in self._history if h["exit_code"] == 0),
                "failed": sum(1 for h in self._history if h["exit_code"] != 0 and not h.get("timed_out")),
                "timed_out": sum(1 for h in self._history if h.get("timed_out")),
                "total_wall_ms": sum(h["execution_time_ms"] for h in self._history),
                "peak_rss_kb": None,
            },
        }


_DOCKER_IMAGE_CANDIDATES = (
    "python:3.13-slim",
    "python:3.12-slim",
    "python:3.11-slim",
    "python:3.10-slim",
    "python:slim",
)


def _resolve_docker_image() -> str:
    settings = get_settings()
    configured = (getattr(settings, "sandbox_docker_image", "") or "").strip()
    if configured:
        logger.info(f"Docker sandbox image: {configured} (explicitly configured)")
        return configured

    import docker as _docker

    try:
        client = _docker.from_env()
        local_tags = {tag.split(":")[0] for img in client.images.list() for tag in img.tags if tag}
        for candidate in _DOCKER_IMAGE_CANDIDATES:
            if candidate.split(":")[0] in local_tags:
                logger.debug(f"Docker sandbox image: {candidate} (found locally)")
                return candidate
    except Exception as exc:
        logger.debug(f"Docker image probe failed, falling back to python:3.12-slim: {exc}")
    return "python:3.12-slim"


def _resolve_workspace_base_dir() -> str:
    settings = get_settings()
    if settings.sandbox_workspace_dir:
        return settings.sandbox_workspace_dir
    src_root = Path(__file__).resolve().parent.parent.parent
    return str(src_root / "workspaces" / "local_sandbox")


class SandboxManager:
    def __init__(
        self,
        *,
        auto_cleanup: bool = True,
        idle_timeout_seconds: int = 1800,
        gc_interval_seconds: int = 300,
        start_cleanup_loop: bool = False,
        event_bus: Any = None,
        max_sandboxes_per_tenant: int = 50,
        shared_concurrency_limit: int = 8,
    ) -> None:
        settings = get_settings()
        self.mode = settings.sandbox_mode
        self._workspace_base_dir = _resolve_workspace_base_dir()
        self._auto_cleanup = auto_cleanup
        self._idle_timeout = idle_timeout_seconds
        self._gc_interval = gc_interval_seconds
        self._sessions: dict[str, SandboxSession] = {}
        self._session_tenant: dict[str, str] = {}
        self._session_owner: dict[str, str] = {}
        self._tenant_sessions: dict[str, set[str]] = {}
        self._lock = asyncio.Lock()
        self._session_last_active: dict[str, float] = {}
        self._cleanup_task: asyncio.Task | None = None
        self._event_bus = event_bus
        self._max_sandboxes_per_tenant = max_sandboxes_per_tenant
        self._shared_concurrency_limit = shared_concurrency_limit
        self._shared_sid_by_tenant: dict[str, str] = {}
        self._session_inflight: dict[str, int] = {}
        self._inflight_lock = threading.Lock()
        self._persist_callback: Callable | None = None
        if start_cleanup_loop:
            self._cleanup_task = safe_create_task(self._cleanup_loop(), name='sandbox_cleanup_loop')
        logger.info(
            f"SandboxManager initialized: mode={self.mode}, workspace_base={self._workspace_base_dir}, "
            f"auto_cleanup={self._auto_cleanup}, idle_timeout={self._idle_timeout}s, gc_interval={self._gc_interval}s, "
            f"shared_concurrency_limit={self._shared_concurrency_limit} (one shared sandbox per tenant by default)"
        )

    async def start_cleanup_loop(self) -> None:
        if self._cleanup_task is None or self._cleanup_task.done():
            self._cleanup_task = safe_create_task(self._cleanup_loop(), name='sandbox_cleanup_loop')
            logger.info("SandboxManager cleanup loop started")

    async def stop_cleanup_loop(self) -> None:
        if self._cleanup_task and not self._cleanup_task.done():
            self._cleanup_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._cleanup_task
            self._cleanup_task = None
            logger.info("SandboxManager cleanup loop stopped")

    async def _cleanup_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self._gc_interval)
                await self._gc_idle_sessions()
                await self._gc_dead_workspaces()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f"sandbox cleanup loop error: {exc}")

    async def _gc_idle_sessions(self) -> None:
        now = time.time()
        stale = [
            sid
            for sid, last in self._session_last_active.items()
            if now - last > self._idle_timeout and sid in self._sessions
        ]
        for sid in stale:
            try:
                await self.destroy(sid)
                logger.info(f"GC: idle sandbox session reclaimed: {sid}")
            except Exception as exc:
                logger.warning(f"GC: failed to reclaim idle session {sid}: {exc}")
            self._session_last_active.pop(sid, None)

    async def _gc_dead_workspaces(self) -> None:
        base = Path(self._workspace_base_dir)
        if not base.exists():
            return
        active_sids = set(self._sessions.keys())
        for entry in base.iterdir():
            if entry.is_dir() and entry.name not in active_sids:
                if (entry / ".keep").exists():
                    continue
                try:
                    shutil.rmtree(entry)
                    logger.info(f"GC: dead workspace directory removed: {entry}")
                except Exception as exc:
                    logger.warning(f"GC: failed to remove dead workspace {entry}: {exc}")

    def _touch_active(self, session_id: str) -> None:
        self._session_last_active[session_id] = time.time()

    async def _publish(self, session_id: str, event_type: str, payload: dict) -> None:
        if self._event_bus is None:
            return
        try:
            import asyncio as _aio

            bus_run_id = f"sandbox:{session_id}"
            coro = self._event_bus.publish(bus_run_id, event_type, payload, thread_id=session_id)
            if _aio.iscoroutine(coro):
                _aio.create_task(coro, name=f"sandbox_event:{session_id}:{event_type}")
        except Exception as exc:
            logger.debug(f"sandbox event publish failed (non-critical): {exc}")

    async def _persist(self, action: str, session_id: str, payload: dict) -> None:
        if self._persist_callback is None:
            return
        try:
            import asyncio as _aio

            coro = self._persist_callback(action, session_id, payload)
            if _aio.iscoroutine(coro):
                _aio.create_task(coro, name=f"sandbox_persist:{session_id}:{action}")
        except Exception as exc:
            logger.debug(f"sandbox persist failed (non-critical): {exc}")

    async def _register_owner(self, session_id: str, uid: str, tenant_id: str) -> None:
        """会话创建即写入关系存储: user#uid → sandbox#session_id owner (7.12).

        失败仅记录日志, 不阻塞会话创建 (execute 时 fail-close 兜底).
        """
        try:
            from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

            await get_permission_adapter().grant(
                "sandbox", session_id, "user", uid, "owner", tenant_id=tenant_id
            )
        except Exception as exc:
            logger.debug(f"sandbox owner grant skipped (non-critical): {exc}")

    async def _unregister_owner(self, session_id: str) -> None:
        owner_uid = self._session_owner.pop(session_id, None)
        if not owner_uid:
            return
        try:
            from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

            await get_permission_adapter().revoke("sandbox", session_id, "user", owner_uid)
        except Exception as exc:
            logger.debug(f"sandbox owner revoke skipped (non-critical): {exc}")

    async def _assert_execute_authorized(
        self, session_id: str, caller_uid: str, caller_tenant: str = ""
    ) -> None:
        """execute 前统一授权 Check sandbox#execute, 未授权 → 拒绝 (fail-close).

        7.12 无调用方上下文 (caller_uid 为空) 默认拒绝; 仅 dev/local/test 显式降级放行,
        prod 一律 fail-close, 避免匿名调用绕过所有权校验.
        """
        if not caller_uid:
            env = get_settings().app_env
            if env not in ("dev", "local", "test"):
                raise PermissionError(
                    f"sandbox execute denied: missing caller context (env={env})"
                )
            logger.debug("sandbox execute skipped authz: no caller_uid (env=%s)", env)
            return
        tenant = caller_tenant or self._session_tenant.get(session_id, "")
        allowed = False
        try:
            from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

            allowed = await get_permission_adapter().authorize(
                "sandbox", session_id, caller_uid, action="execute", tenant_id=tenant
            )
        except Exception as exc:
            logger.warning(f"sandbox execute authz check failed (fail-close): {exc}")
            allowed = False
        if not allowed:
            raise PermissionError(
                f"sandbox execute denied for user {caller_uid} on session {session_id}"
            )

    def _compute_session_id(self, uid: str, thread_id: str) -> str:
        raw = f"{uid}:{thread_id}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def _compute_shared_session_id(self, tenant_id: str) -> str:
        return f"shared-{tenant_id}"

    def _inflight_get(self, session_id: str) -> int:
        with self._inflight_lock:
            return self._session_inflight.get(session_id, 0)

    def _inflight_inc(self, session_id: str) -> None:
        with self._inflight_lock:
            self._session_inflight[session_id] = self._session_inflight.get(session_id, 0) + 1

    def _inflight_dec(self, session_id: str) -> None:
        with self._inflight_lock:
            cur = self._session_inflight.get(session_id, 0)
            if cur <= 1:
                self._session_inflight.pop(session_id, None)
            else:
                self._session_inflight[session_id] = cur - 1

    async def acquire(
        self,
        uid: str,
        thread_id: str,
        workdir: str | None = None,
        tenant_id: str = "default",
    ) -> SandboxSession:
        per_thread_sid = self._compute_session_id(uid, thread_id)

        shared_sid = self._shared_sid_by_tenant.get(tenant_id)
        if shared_sid is not None:
            shared = self._sessions.get(shared_sid)
            if shared is not None and shared._active and self._inflight_get(shared_sid) < self._shared_concurrency_limit:
                self._touch_active(shared_sid)
                await self._register_owner(shared_sid, uid, tenant_id)
                await self._publish(
                    shared_sid,
                    "sandbox_reused",
                    {
                        "session_id": shared_sid,
                        "uid": uid,
                        "thread_id": thread_id,
                        "tenant_id": tenant_id,
                        "shared": True,
                        "inflight": self._inflight_get(shared_sid),
                    },
                )
                return shared
            if shared is None:
                session_id = shared_sid
            else:
                session_id = per_thread_sid
        else:
            session_id = self._compute_shared_session_id(tenant_id)

        if session_id in self._sessions:
            session = self._sessions[session_id]
            if session._active:
                self._touch_active(session_id)
                await self._publish(
                    session_id,
                    "sandbox_reused",
                    {
                        "session_id": session_id,
                        "uid": uid,
                        "thread_id": thread_id,
                        "tenant_id": tenant_id,
                        "shared": session_id == self._shared_sid_by_tenant.get(tenant_id),
                    },
                )
                return session
            del self._sessions[session_id]

        async with self._lock:
            tenant_count = len(self._tenant_sessions.get(tenant_id, set()))
            if tenant_count >= self._max_sandboxes_per_tenant:
                raise RuntimeError(
                    f"tenant {tenant_id} exceeded max concurrent sandboxes ({self._max_sandboxes_per_tenant})"
                )

            workdir = workdir or str(Path(self._workspace_base_dir) / session_id)
            workdir_path = Path(workdir)
            workdir_path.mkdir(parents=True, exist_ok=True)

            if self.mode == "docker":
                try:
                    session: SandboxSession = DockerSandboxSession(
                        session_id=session_id,
                        workdir=str(workdir_path),
                        mode="docker",
                    )
                    await session.start()
                except Exception as exc:
                    logger.warning(f"DockerSandboxSession failed ({exc}), falling back to local")
                    session = await self._create_local_session(session_id, str(workdir_path), uid, thread_id)
            else:
                session = await self._create_local_session(session_id, str(workdir_path), uid, thread_id)

            self._sessions[session_id] = session
            self._session_tenant[session_id] = tenant_id
            self._session_owner[session_id] = uid
            self._tenant_sessions.setdefault(tenant_id, set()).add(session_id)
            self._touch_active(session_id)
            if session_id == self._compute_shared_session_id(tenant_id):
                self._shared_sid_by_tenant[tenant_id] = session_id
            await self._register_owner(session_id, uid, tenant_id)
            await self._publish(
                session_id,
                "sandbox_created",
                {
                    "session_id": session_id,
                    "mode": session.mode,
                    "uid": uid,
                    "thread_id": thread_id,
                    "tenant_id": tenant_id,
                    "workdir": session.workdir,
                },
            )
            await self._persist(
                "create",
                session_id,
                {
                    "session_id": session_id,
                    "mode": session.mode,
                    "uid": uid,
                    "thread_id": thread_id,
                    "tenant_id": tenant_id,
                    "workdir": session.workdir,
                },
            )
            return session

    async def _create_local_session(self, session_id: str, workdir: str, uid: str, thread_id: str) -> SandboxSession:
        from agentportcore.engine.workspaces.local_sandbox.config import LocalSandboxConfig
        from agentportcore.engine.workspaces.local_sandbox.session import LocalSandboxSession as EnhancedLocalSession

        config = LocalSandboxConfig(workspace_base_dir=self._workspace_base_dir)
        enhanced = EnhancedLocalSession(
            session_id=session_id,
            uid=uid,
            thread_id=thread_id,
            config=config,
        )
        await enhanced.start()

        class _SandboxSessionAdapter(SandboxSession):
            def __init__(self, enhanced_session: EnhancedLocalSession, workdir_str: str, auto_cleanup: bool) -> None:
                super().__init__(
                    session_id=enhanced_session.session_id,
                    workdir=workdir_str,
                    mode="local",
                )
                self._enhanced = enhanced_session
                self._active = True
                self._auto_cleanup = auto_cleanup

            async def execute(
                self, command: str, timeout: int = 180, chunk_callback: Any | None = None
            ) -> tuple[int, str, str]:
                result = await self._enhanced.execute(command, timeout=timeout, chunk_callback=chunk_callback)
                return result.exit_code, result.stdout, result.stderr

            async def stop(self) -> None:
                await self._enhanced.stop(cleanup_workspace=self._auto_cleanup)
                self._active = False

            @property
            def _command_count(self) -> int:
                return self._enhanced.command_count

        return _SandboxSessionAdapter(enhanced, workdir, self._auto_cleanup)

    async def execute(
        self,
        session_id: str,
        command: str,
        timeout: int = 180,
        *,
        caller_uid: str = "",
        caller_tenant: str = "",
    ) -> tuple[int, str, str]:
        session = self._sessions.get(session_id)
        if session is None:
            raise RuntimeError(f"sandbox session {session_id} not found")
        await self._assert_execute_authorized(session_id, caller_uid, caller_tenant)
        self._touch_active(session_id)

        import asyncio as _aio
        import uuid as _uuid

        cmd_id = f"cmd_{_uuid.uuid4().hex[:12]}"

        await self._publish(
            session_id,
            "sandbox_command_started",
            {
                "session_id": session_id,
                "command_id": cmd_id,
                "command": command[:500],
                "timeout": timeout,
            },
        )

        chunk_seq = 0
        pending_chunks: list[dict[str, Any]] = []
        flush_handle: _aio.Handle | None = None
        _loop = _aio.get_running_loop()
        _flush_lock = _aio.Lock()
        CHUNK_DEBOUNCE_MS = get_settings().sandbox_chunk_debounce_ms

        async def _do_flush() -> None:
            nonlocal flush_handle
            async with _flush_lock:
                if not pending_chunks:
                    flush_handle = None
                    return
                batch = list(pending_chunks)
                pending_chunks.clear()
                flush_handle = None
            await self._publish(
                session_id,
                "sandbox_command_output_chunk",
                {
                    "session_id": session_id,
                    "command_id": cmd_id,
                    "combined": True,
                    "chunks": batch,
                    "first_seq": batch[0]["seq"],
                    "last_seq": batch[-1]["seq"],
                },
            )

        def _schedule_flush() -> None:
            nonlocal flush_handle
            if flush_handle is not None:
                return
            flush_handle = _loop.call_later(CHUNK_DEBOUNCE_MS / 1000.0, lambda: _aio.ensure_future(_do_flush()))

        async def _chunk_callback(stream: str, text: str) -> None:
            nonlocal chunk_seq
            chunk_seq += 1
            pending_chunks.append({"stream": stream, "data": text, "seq": chunk_seq})
            _schedule_flush()

        self._inflight_inc(session_id)
        try:
            rc, stdout, stderr = await session.execute(command, timeout, chunk_callback=_chunk_callback)
        finally:
            self._inflight_dec(session_id)

        if flush_handle is not None:
            flush_handle.cancel()
            flush_handle = None
        if pending_chunks:
            batch = list(pending_chunks)
            pending_chunks.clear()
            await self._publish(
                session_id,
                "sandbox_command_output_chunk",
                {
                    "session_id": session_id,
                    "command_id": cmd_id,
                    "combined": True,
                    "chunks": batch,
                    "first_seq": batch[0]["seq"],
                    "last_seq": batch[-1]["seq"],
                },
            )

        await self._publish(
            session_id,
            "sandbox_command_finished",
            {
                "session_id": session_id,
                "command_id": cmd_id,
                "command": command[:500],
                "exit_code": rc,
                "stdout_len": len(stdout),
                "stderr_len": len(stderr),
                "total_chunks": chunk_seq,
            },
        )

        await self._publish(
            session_id,
            "sandbox_command_executed",
            {
                "session_id": session_id,
                "command_id": cmd_id,
                "command": command[:500],
                "exit_code": rc,
                "stdout_len": len(stdout),
                "stderr_len": len(stderr),
                "history_item": session.get_history(offset=0, limit=1, newest_first=True)["items"][0],
            },
        )
        await self._persist(
            "history",
            session_id,
            {
                "command": command[:2000],
                "exit_code": rc,
                "stdout": stdout[:2000],
                "stderr": stderr[:500],
            },
        )
        return rc, stdout, stderr

    async def execute_checked(
        self,
        session_id: str,
        command: str,
        *,
        timeout: int = 180,
        caller_uid: str = "",
        caller_tenant: str = "",
    ) -> tuple[int, str, str]:
        """供 MCP / SandboxPort 适配器复用: 先做所有权校验, 再直接执行 (无事件流)."""
        session = self._sessions.get(session_id)
        if session is None:
            raise RuntimeError(f"sandbox session {session_id} not found")
        await self._assert_execute_authorized(
            session_id, caller_uid, caller_tenant or self._session_tenant.get(session_id, "")
        )
        self._touch_active(session_id)
        self._inflight_inc(session_id)
        try:
            return await session.execute(command, timeout)
        finally:
            self._inflight_dec(session_id)

    async def destroy(self, session_id: str) -> None:
        session = self._sessions.pop(session_id, None)
        tenant = self._session_tenant.pop(session_id, None)
        await self._unregister_owner(session_id)
        if tenant is not None:
            tenant_set = self._tenant_sessions.get(tenant)
            if tenant_set is not None:
                tenant_set.discard(session_id)
                if not tenant_set:
                    self._tenant_sessions.pop(tenant, None)
            if self._shared_sid_by_tenant.get(tenant) == session_id:
                self._shared_sid_by_tenant.pop(tenant, None)
        self._session_inflight.pop(session_id, None)
        if session:
            await session.stop()
            self._session_last_active.pop(session_id, None)
            await self._publish(
                session_id,
                "sandbox_destroyed",
                {
                    "session_id": session_id,
                    "mode": session.mode,
                    "tenant_id": tenant,
                    "command_count": getattr(session, "_command_count", 0),
                },
            )
            await self._persist("destroy", session_id, {"tenant_id": tenant})
            logger.debug(f"sandbox session destroyed: {session_id}")

    async def destroy_all(self) -> None:
        for sid in list(self._sessions.keys()):
            await self.destroy(sid)

    def list_sessions(self) -> list[dict]:
        results: list[dict] = []
        for sid, s in self._sessions.items():
            base: dict[str, Any] = {
                "session_id": sid,
                "mode": s.mode,
                "workdir": s.workdir,
                "active": s._active,
                "command_count": getattr(s, "_command_count", 0),
            }
            enhanced = getattr(s, "_enhanced", None)
            if enhanced is not None:
                status = enhanced.get_status()
                base.update(
                    {
                        "uid": enhanced._uid,
                        "thread_id": enhanced._thread_id,
                        "disk_usage_bytes": status.get("disk_usage_bytes", 0),
                        "execution_metrics": status.get("execution_metrics"),
                    }
                )
            elif isinstance(s, DockerSandboxSession):
                status = s.get_status()
                base.update(
                    {
                        "uid": "docker-uid",
                        "thread_id": "docker-thread",
                        "disk_usage_bytes": status.get("disk_usage_bytes", 0),
                        "execution_metrics": status.get("execution_metrics"),
                        "container_id": status.get("container_id"),
                        "image": status.get("image"),
                    }
                )
            results.append(base)
        return results

    def get_session_status(self, session_id: str) -> dict | None:
        session = self._sessions.get(session_id)
        if session is None:
            return None
        enhanced = getattr(session, "_enhanced", None)
        if enhanced is not None:
            return enhanced.get_status()
        if isinstance(session, DockerSandboxSession):
            return session.get_status()
        return {
            "session_id": session.session_id,
            "mode": session.mode,
            "workdir": session.workdir,
            "active": session._active,
        }

    def list_session_files(self, session_id: str, relative_path: str = ".", *, recursive: bool = False) -> list[dict]:
        session = self._sessions.get(session_id)
        if session is None:
            raise RuntimeError(f"sandbox session {session_id} not found")
        enhanced = getattr(session, "_enhanced", None)
        if enhanced is None:
            raise RuntimeError("file listing only available for local mode sessions")
        return enhanced.workspace.list_files(recursive=recursive)

    def read_session_file(self, session_id: str, relative_path: str, *, as_bytes: bool = False) -> str | bytes:
        session = self._sessions.get(session_id)
        if session is None:
            raise RuntimeError(f"sandbox session {session_id} not found")
        enhanced = getattr(session, "_enhanced", None)
        if enhanced is None:
            raise RuntimeError("file reading only available for local mode sessions")
        return enhanced.workspace.read_file(relative_path, as_bytes=as_bytes)

    def write_session_file(self, session_id: str, relative_path: str, content: str | bytes) -> dict[str, Any]:
        session = self._sessions.get(session_id)
        if session is None:
            raise RuntimeError(f"sandbox session {session_id} not found")
        enhanced = getattr(session, "_enhanced", None)
        if enhanced is None:
            raise RuntimeError("file writing only available for local mode sessions")
        path = enhanced.workspace.write_file(relative_path, content)
        self._touch_active(session_id)
        return {
            "path": relative_path,
            "absolute_path": str(path),
            "bytes": len(content) if isinstance(content, bytes) else len(content.encode()),
        }

    def upload_session_file(
        self,
        session_id: str,
        relative_path: str,
        data: bytes,
        *,
        overwrite: bool = True,
    ) -> dict[str, Any]:
        session = self._sessions.get(session_id)
        if session is None:
            raise RuntimeError(f"sandbox session {session_id} not found")
        enhanced = getattr(session, "_enhanced", None)
        if enhanced is None:
            raise RuntimeError("file upload only available for local mode sessions")
        ws = enhanced.workspace
        if ws.file_exists(relative_path) and not overwrite:
            raise FileExistsError(f"file already exists: {relative_path}")
        path = ws.write_file(relative_path, data)
        self._touch_active(session_id)
        return {"path": relative_path, "absolute_path": str(path), "bytes": len(data), "overwritten": overwrite}

    def delete_session_file(self, session_id: str, relative_path: str) -> dict[str, Any]:
        session = self._sessions.get(session_id)
        if session is None:
            raise RuntimeError(f"sandbox session {session_id} not found")
        enhanced = getattr(session, "_enhanced", None)
        if enhanced is None:
            raise RuntimeError("file deletion only available for local mode sessions")
        ws = enhanced.workspace
        existed = ws.file_exists(relative_path)
        ws.delete_path(relative_path)
        self._touch_active(session_id)
        return {"path": relative_path, "existed_before_delete": existed}

    def download_session_file(self, session_id: str, relative_path: str) -> tuple[bytes, str]:
        session = self._sessions.get(session_id)
        if session is None:
            raise RuntimeError(f"sandbox session {session_id} not found")
        enhanced = getattr(session, "_enhanced", None)
        if enhanced is None:
            raise RuntimeError("file download only available for local mode sessions")
        ws = enhanced.workspace
        data = ws.read_file(relative_path, as_bytes=True)
        abs_path = ws.resolve_path(relative_path)
        filename = os.path.basename(relative_path.rstrip("/")) or abs_path.name
        self._touch_active(session_id)
        return data, filename

    def get_session_history(
        self,
        session_id: str,
        *,
        offset: int = 0,
        limit: int = 50,
        newest_first: bool = True,
    ) -> dict[str, Any]:
        session = self._sessions.get(session_id)
        if session is None:
            raise RuntimeError(f"sandbox session {session_id} not found")
        enhanced = getattr(session, "_enhanced", None)
        if enhanced is not None:
            return enhanced.get_history(offset=offset, limit=limit, newest_first=newest_first)
        if isinstance(session, DockerSandboxSession):
            return session.get_history(offset=offset, limit=limit, newest_first=newest_first)
        return {"total": 0, "offset": offset, "limit": limit, "newest_first": newest_first, "items": []}

    def rename_session_file(self, session_id: str, from_path: str, to_path: str) -> dict[str, Any]:
        session = self._sessions.get(session_id)
        if session is None:
            raise RuntimeError(f"sandbox session {session_id} not found")
        enhanced = getattr(session, "_enhanced", None)
        if enhanced is None:
            raise RuntimeError("rename only available for local mode sessions")
        ws = enhanced.workspace
        src = ws.resolve_path(from_path)
        dst = ws.resolve_path(to_path)
        if not src.exists():
            raise FileNotFoundError(f"source not found: {from_path}")
        os.rename(src, dst)
        self._touch_active(session_id)
        return {"from": from_path, "to": to_path}

    def create_session_file(self, session_id: str, relative_path: str, content: str = "") -> dict[str, Any]:
        return self.write_session_file(session_id, relative_path, content)

    def create_session_directory(self, session_id: str, relative_path: str) -> dict[str, Any]:
        session = self._sessions.get(session_id)
        if session is None:
            raise RuntimeError(f"sandbox session {session_id} not found")
        enhanced = getattr(session, "_enhanced", None)
        if enhanced is None:
            raise RuntimeError("mkdir only available for local mode sessions")
        ws = enhanced.workspace
        abs_path = ws.resolve_path(relative_path)
        abs_path.mkdir(parents=True, exist_ok=True)
        self._touch_active(session_id)
        return {"path": relative_path, "created": True}

    def get_workspace_base_dir(self) -> str:
        return self._workspace_base_dir

    async def set_mode(self, mode: Literal["local", "docker"]) -> None:
        if mode == self.mode:
            return
        logger.warning(f"Sandbox mode changed: {self.mode} -> {mode}, destroying all active sessions")
        await self.destroy_all()
        self.mode = mode


sandbox_manager = SandboxManager()
