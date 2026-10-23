from __future__ import annotations

import asyncio
import re
import secrets
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from agentportcore.engine.workspaces.local_sandbox.config import LocalSandboxConfig
from agentportcore.engine.workspaces.local_sandbox.workspace import LocalWorkspace

if TYPE_CHECKING:
    from collections.abc import Callable


BLOCKED_KEYWORDS = [
    "sudo",
    "rm -rf /",
    "mkfs",
    "curl",
    "wget",
    ":(){",
    "dd if=/dev",
    "> /dev/sda",
    "chmod +s",
]


@dataclass
class CommandResult:
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    duration_ms: float = 0.0


@dataclass
class CommandRecord:
    command: str
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    timestamp: float = 0.0


class LocalSandboxSession:
    def __init__(
        self,
        session_id: str | None = None,
        config: LocalSandboxConfig | None = None,
        uid: str | None = None,
        thread_id: str | None = None,
    ) -> None:
        self._session_id = session_id or f"sess-{uuid.uuid4().hex[:12]}"
        self._config = config or LocalSandboxConfig()
        self._uid = uid
        self._thread_id = thread_id
        self._active = False
        self._command_count = 0
        self._history: list[CommandRecord] = []
        self._envs: dict[str, str] = {}
        self._workspace: LocalWorkspace | None = None

    @property
    def uid(self) -> str | None:
        return self._uid

    @property
    def thread_id(self) -> str | None:
        return self._thread_id

    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def command_count(self) -> int:
        return self._command_count

    @property
    def workspace(self) -> LocalWorkspace | None:
        return self._workspace

    @property
    def history(self) -> list[CommandRecord]:
        return list(self._history)

    async def start(self) -> None:
        base_dir = Path(self._config.workspace_base_dir)
        base_dir.mkdir(parents=True, exist_ok=True)
        self._workspace = LocalWorkspace(base_dir, session_id=self._session_id)
        self._active = True

    async def stop(self, cleanup_workspace: bool = False) -> None:
        self._active = False
        if cleanup_workspace and self._workspace is not None:
            self._workspace.cleanup()
            self._workspace = None

    def set_env(self, key: str, value: str) -> None:
        self._envs[key] = value

    def get_env(self, key: str) -> str | None:
        return self._envs.get(key)

    def _is_blocked(self, command: str) -> bool:
        cmd_lower = command.lower()
        for keyword in BLOCKED_KEYWORDS:
            if keyword in cmd_lower:
                return True
        for pattern in self._config.blocked_patterns:
            if re.search(pattern, command, re.IGNORECASE):
                return True
        return False

    async def execute(
        self,
        command: str,
        language: str | None = None,
        timeout: float | None = None,
        chunk_callback: Callable[[str, str], Any] | None = None,
    ) -> CommandResult:
        if not self._active:
            raise RuntimeError(f"Session {self._session_id} is not active")
        if not command or not command.strip():
            result = CommandResult(exit_code=-1, stderr="Empty command")
            self._record(command, result)
            return result
        if self._command_count >= self._config.max_commands_per_session:
            result = CommandResult(exit_code=-1, stderr="Command limit exceeded")
            self._record(command, result)
            return result
        if self._is_blocked(command):
            result = CommandResult(exit_code=-1, stderr="Security blocked command (denied)")
            self._record(command, result)
            return result

        timeout_actual = timeout if timeout is not None else self._config.command_timeout
        env = {**dict(self._envs)}

        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=str(self._workspace.workspace_dir) if self._workspace else None,
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_actual)
                result = CommandResult(
                    exit_code=proc.returncode if proc.returncode is not None else -1,
                    stdout=stdout.decode(errors="replace"),
                    stderr=stderr.decode(errors="replace"),
                    timed_out=False,
                )
            except asyncio.TimeoutError:
                proc.kill()
                result = CommandResult(exit_code=-1, stderr="Command timed out", timed_out=True)
        except Exception as e:
            result = CommandResult(exit_code=-1, stderr=str(e))

        self._record(command, result)
        return result

    async def execute_python(self, code: str) -> CommandResult:
        return await self.execute(f"python3 -c {code!r}", language="python")

    async def execute_and_collect_output(self, command: str) -> str:
        result = await self.execute(command)
        return result.stdout

    def _record(self, command: str, result: CommandResult) -> None:
        self._command_count += 1
        import time
        self._history.append(
            CommandRecord(
                command=command,
                exit_code=result.exit_code,
                stdout=result.stdout,
                stderr=result.stderr,
                timed_out=result.timed_out,
                timestamp=time.time(),
            )
        )

    def get_status(self) -> dict:
        return {
            "session_id": self._session_id,
            "mode": "local",
            "active": self._active,
            "command_count": self._command_count,
            "recent_commands": [{"command": r.command, "exit_code": r.exit_code} for r in self._history[-10:]],
        }