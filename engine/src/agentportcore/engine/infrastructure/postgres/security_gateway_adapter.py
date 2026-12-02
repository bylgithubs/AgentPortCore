from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.ports.security_gateway import SecurityGatewayPort, SecurityResult
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import AgentRun, AppUser, Conversation, Project
from loguru import logger
from sqlalchemy import select, text


class SecurityViolation(Exception):
    pass


async def _ensure_user_exists(uid: str) -> None:
    async with db_manager.session() as db:
        result = await db.execute(select(AppUser).where(AppUser.uid == uid))
        if result.scalar_one_or_none() is None:
            user = AppUser(uid=uid, username=f"user-{uid[:8]}")
            db.add(user)
            await db.commit()


async def verify_user_access(uid: str) -> SecurityResult:
    await _ensure_user_exists(uid)
    async with db_manager.read_session() as db:
        result = await db.execute(select(AppUser).where(AppUser.uid == uid, ~AppUser.is_deleted))
        if result.scalar_one_or_none() is None:
            return SecurityResult(passed=False, level="user", details={"uid": uid, "reason": "user_not_found"})
    return SecurityResult(passed=True, level="user")


def _authz_fail_open() -> bool:
    """与 get_permission_adapter 保持一致的 dev_fail_open 决策 (prod 一律 fail-close)."""
    try:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        return s.app_env != "prod" and getattr(s, "dev_fail_open", False)
    except Exception:
        return False


async def verify_project_access(uid: str, project_id: int | None) -> SecurityResult:
    if not uid:
        return SecurityResult(passed=False, level="project", details={"reason": "empty_uid"})

    resolved_id: int | None = None
    owner_uid: str | None = None
    tenant_id = "global"

    async with db_manager.session() as db:
        if project_id is None:
            existing = await db.execute(
                select(Project).where(Project.uid == uid, ~Project.is_deleted).limit(1)
            )
            proj = existing.scalar_one_or_none()
            if proj is None:
                user_row = await db.execute(select(AppUser.tenant_id).where(AppUser.uid == uid))
                tenant_id = user_row.scalar_one_or_none() or "global"
                proj = Project(
                    uid=uid, tenant_id=tenant_id, name=f"Default Project ({uid[:8]})"
                )
                db.add(proj)
                await db.flush()
        else:
            row = await db.execute(
                select(Project).where(Project.id == project_id, ~Project.is_deleted).limit(1)
            )
            proj = row.scalar_one_or_none()
            if proj is None:
                return SecurityResult(
                    passed=False,
                    level="project",
                    details={"project_id": project_id, "uid": uid, "reason": "project_not_found"},
                )
        resolved_id = proj.id
        owner_uid = proj.uid
        tenant_id = proj.tenant_id or "global"
        await db.commit()

    # 保留原有归属强校验, 防止越权 self-heal
    if owner_uid != uid:
        return SecurityResult(
            passed=False,
            level="project",
            details={"project_id": resolved_id, "uid": uid, "reason": "project_forbidden"},
        )

    # P0-b: project 资源收敛到统一授权端口 — 写入 owner tuple (幂等) + authorize
    try:
        from agentportcore.engine.infrastructure.postgres.permission_adapter import (
            get_permission_adapter,
        )

        adapter = get_permission_adapter()
        await adapter.grant("project", str(resolved_id), "user", uid, "owner", tenant_id=tenant_id)
        allowed = await adapter.authorize(
            "project", str(resolved_id), uid, action="read", tenant_id=tenant_id
        )
    except Exception as exc:
        logger.warning(f"[authz] project authorize failed uid={uid} project={resolved_id}: {exc}")
        # 基础设施异常: dev_fail_open 放行 (DB 归属已校验); prod fail-close 拒绝
        if _authz_fail_open():
            return SecurityResult(
                passed=True,
                level="project",
                details={"project_id": resolved_id, "authz": "degraded"},
            )
        return SecurityResult(
            passed=False,
            level="project",
            details={"project_id": resolved_id, "uid": uid, "reason": "project_authorize_failed"},
        )
    if not allowed:
        return SecurityResult(
            passed=False,
            level="project",
            details={"project_id": resolved_id, "uid": uid, "reason": "project_not_authorized"},
        )
    return SecurityResult(passed=True, level="project", details={"project_id": resolved_id})


async def _authorize_parent_project(
    uid: str, project_id: int | None, *, level: str, label: str
) -> SecurityResult:
    """将 conversation/run 授权归约到父 project 的统一端口授权 (P2 老安全网关收敛).

    conversation/run 未在 SpiceDB Schema 中定义为独立资源, 故不新建资源类型
    (避免未来切流 400), 而是归约到其父 project 的 ReBAC 授权. project 层
    (verify_project_access) 已对同一 project 完成 owner tuple self-heal + authorize,
    此处为资源层显式路由到 PermissionPort, 保持统一授权平面与审计归因.
    基础设施异常时 dev_fail_open 降级放行 (prod fail-close), 与 project 层一致.
    """
    if project_id is None:
        return SecurityResult(
            passed=True,
            level=level,
            details={"authz": "degraded", "reason": "no_parent_project"},
        )
    tenant_id = "global"
    try:
        async with db_manager.read_session() as db:
            row = await db.execute(select(Project.tenant_id).where(Project.id == project_id))
            tenant_id = row.scalar_one_or_none() or "global"
    except Exception as exc:
        logger.debug(f"[authz] {label} tenant lookup failed project={project_id}: {exc}")
    try:
        from agentportcore.engine.infrastructure.postgres.permission_adapter import (
            get_permission_adapter,
        )

        adapter = get_permission_adapter()
        allowed = await adapter.authorize(
            "project", str(project_id), uid, action="read", tenant_id=tenant_id
        )
    except Exception as exc:
        logger.warning(f"[authz] {label} authorize failed uid={uid} project={project_id}: {exc}")
        if _authz_fail_open():
            return SecurityResult(
                passed=True, level=level, details={"project_id": project_id, "authz": "degraded"}
            )
        return SecurityResult(
            passed=False,
            level=level,
            details={"project_id": project_id, "uid": uid, "reason": f"{label}_authorize_failed"},
        )
    if not allowed:
        return SecurityResult(
            passed=False,
            level=level,
            details={"project_id": project_id, "uid": uid, "reason": f"{label}_not_authorized"},
        )
    return SecurityResult(passed=True, level=level, details={"project_id": project_id})


async def verify_conversation_access(
    uid: str, thread_id: str, *, expected_project_id: int | None = None
) -> SecurityResult:
    async with db_manager.read_session() as db:
        result = await db.execute(
            select(Conversation).where(Conversation.conversation_thread_id == thread_id)
        )
        conv = result.scalar_one_or_none()
    if conv is None:
        return SecurityResult(
            passed=False,
            level="conversation",
            details={"thread_id": thread_id, "uid": uid, "reason": "conversation_not_found"},
        )
    if expected_project_id is not None and conv.project_id != expected_project_id:
        return SecurityResult(
            passed=False,
            level="conversation",
            details={
                "thread_id": thread_id,
                "uid": uid,
                "project_id": conv.project_id,
                "expected_project_id": expected_project_id,
                "reason": "conversation_project_mismatch",
            },
        )
    if conv.uid != uid:
        return SecurityResult(
            passed=False,
            level="conversation",
            details={"thread_id": thread_id, "uid": uid, "reason": "conversation_forbidden"},
        )
    return await _authorize_parent_project(
        uid, conv.project_id, level="conversation", label="conversation"
    )


async def verify_run_access(
    uid: str, run_id: str, *, expected_project_id: int | None = None
) -> SecurityResult:
    run_id_norm = run_id.replace("-", "") if run_id else run_id
    async with db_manager.read_session() as db:
        result = await db.execute(select(AgentRun).where(AgentRun.id == run_id_norm))
        run = result.scalar_one_or_none()
    if run is None:
        return SecurityResult(
            passed=False,
            level="run",
            details={"run_id": run_id, "uid": uid, "reason": "run_not_found"},
        )
    if expected_project_id is not None and run.project_id != expected_project_id:
        return SecurityResult(
            passed=False,
            level="run",
            details={
                "run_id": run_id,
                "uid": uid,
                "project_id": run.project_id,
                "expected_project_id": expected_project_id,
                "reason": "run_project_mismatch",
            },
        )
    if run.uid != uid:
        return SecurityResult(
            passed=False,
            level="run",
            details={"run_id": run_id, "uid": uid, "reason": "run_forbidden"},
        )
    return await _authorize_parent_project(uid, run.project_id, level="run", label="run")


async def verify_four_layer_gate(
    uid: str, *, project_id: int | None = None, thread_id: str | None = None, run_id: str | None = None
) -> SecurityResult:
    if not uid:
        logger.warning("security gate BLOCKED: empty uid")
        return SecurityResult(passed=False, level="user", details={"reason": "empty_uid"})

    layers: list[tuple[str, Any]] = [
        ("user", lambda: verify_user_access(uid)),
        ("project", lambda: verify_project_access(uid, project_id)),
    ]
    if thread_id:
        layers.append(
            ("conversation", lambda: verify_conversation_access(uid, thread_id, expected_project_id=project_id))
        )
    if run_id:
        layers.append(
            ("run", lambda: verify_run_access(uid, run_id, expected_project_id=project_id))
        )

    for level_name, checker in layers:
        result = await checker()
        if not result.passed:
            logger.warning(
                f"security gate BLOCKED uid={uid} level={level_name} "
                f"project_id={project_id} thread_id={thread_id} run_id={run_id}: {result.details}"
            )
            return result

    logger.info(
        f"security gate PASSED uid={uid} layers={[layer[0] for layer in layers]} "
        f"project_id={project_id} thread_id={thread_id} run_id={run_id}"
    )
    return SecurityResult(passed=True, level="all")


async def ensure_rls_policies() -> None:
    async with db_manager.session() as db:
        if not _is_postgres(db):
            logger.debug("RLS policies skipped: not PostgreSQL (dev/test sqlite)")
            return
        for table in (
            "agent_runs",
            "messages",
            "conversations",
            "knowledge_chunks",
            "knowledge_bases",
            "knowledge_graph_entities",
            "knowledge_graph_relations",
        ):
            policy_name = f"orchestr_{table}_uid_isolation"
            check = await db.execute(
                text("SELECT EXISTS (SELECT 1 FROM pg_policies WHERE tablename = :table AND policyname = :policy)"),
                {"table": table, "policy": policy_name},
            )
            exists = check.scalar()
            if not exists:
                try:
                    await db.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
                    if table == "messages":
                        await db.execute(
                            text(
                                f"CREATE POLICY {policy_name} ON {table} "
                                f"USING (conversation_thread_id IN (SELECT conversation_thread_id FROM conversations WHERE uid = current_setting('app.current_user', true)))"
                            )
                        )
                    elif table == "conversations":
                        await db.execute(
                            text(
                                f"CREATE POLICY {policy_name} ON {table} "
                                f"USING (uid = current_setting('app.current_user', true))"
                            )
                        )
                    else:
                        await db.execute(
                            text(
                                f"CREATE POLICY {policy_name} ON {table} "
                                f"USING (uid = current_setting('app.current_user', true))"
                            )
                        )
                    logger.info(f"RLS policy created: {policy_name} on {table}")
                except Exception as exc:
                    logger.error(
                        f"RLS policy creation FAILED for {table} (may need superuser; "
                        f"row-level isolation NOT active until fixed): {exc}",
                        exc_info=True,
                    )

        for table in ("store", "checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            policy_name = f"langgraph_{table}_tenant_isolation"
            try:
                check = await db.execute(
                    text("SELECT EXISTS (SELECT 1 FROM pg_policies WHERE tablename = :table AND policyname = :policy)"),
                    {"table": table, "policy": policy_name},
                )
                if not check.scalar():
                    await db.execute(text(f"ALTER TABLE IF EXISTS {table} ENABLE ROW LEVEL SECURITY"))
                    if table == "store":
                        await db.execute(
                            text(
                                f"CREATE POLICY {policy_name} ON {table} "
                                f"USING (split_part(prefix, ':', 2) IN (SELECT conversation_thread_id FROM conversations WHERE uid = current_setting('app.current_user', true)))"
                            )
                        )
                    else:
                        await db.execute(
                            text(
                                f"CREATE POLICY {policy_name} ON {table} "
                                f"USING (thread_id IN (SELECT conversation_thread_id FROM conversations WHERE uid = current_setting('app.current_user', true)))"
                            )
                        )
                    logger.info(f"RLS policy created: {policy_name} on {table}")
            except Exception as exc:
                logger.debug(f"RLS policy skipped for {table}: {exc}")


def _is_postgres(db) -> bool:
    """判断当前会话是否为 PostgreSQL (RLS / schema 隔离仅 PG 生效)."""
    try:
        return "postgres" in str(db.bind.dialect.name)
    except Exception:
        return False


async def set_rls_user(uid: str) -> None:
    """设置 RLS 当前用户上下文 (仅 PostgreSQL; sqlite/dev 环境无操作).

    PG 上设置失败会向上抛异常, 由调用方 (run_executor) fail-close 终止执行.
    """
    async with db_manager.session() as db:
        if not _is_postgres(db):
            return
        await db.execute(text("SELECT set_config('app.current_user', :uid, true)"), {"uid": uid})


TENANT_SCHEMA_PREFIX = "tenant_"


async def ensure_tenant_schema(tenant_id: str) -> str:
    """为租户创建独立 schema (实施方案 multi_tenant_isolation.schema_rls).

    每个租户拥有独立 schema (tenant_schema_prefix + tenant_id), 实现数据物理隔离.
    返回 schema 名称.
    """
    schema_name = f"{TENANT_SCHEMA_PREFIX}{tenant_id}"
    async with db_manager.session() as db:
        try:
            await db.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"'))
            await db.commit()
            logger.info(f"[tenant_schema] ensured schema={schema_name}")
        except Exception as exc:
            logger.debug(f"[tenant_schema] create schema skipped: {exc}")
    return schema_name


async def set_tenant_context(tenant_id: str, uid: str | None = None) -> None:
    """设置租户上下文 — schema + RLS 用户 (实施方案 multi_tenant_isolation).

    - schema: 设置 search_path 到租户独立 schema (物理隔离)
    - RLS: 设置 app.current_user (逻辑隔离)
    仅 PostgreSQL 生效; sqlite/dev 环境无操作.
    """
    schema_name = f"{TENANT_SCHEMA_PREFIX}{tenant_id}"
    async with db_manager.session() as db:
        if not _is_postgres(db):
            return
        try:
            await db.execute(
                text("SELECT set_config('app.current_tenant', :tenant, true)"),
                {"tenant": tenant_id},
            )
            await db.execute(
                text(f'SET search_path TO "{schema_name}", public'),
            )
            if uid:
                await db.execute(
                    text("SELECT set_config('app.current_user', :uid, true)"),
                    {"uid": uid},
                )
            await db.commit()
        except Exception as exc:
            logger.debug(f"[tenant_context] set context skipped: {exc}")


def get_tenant_schema(tenant_id: str) -> str:
    """获取租户 schema 名称."""
    return f"{TENANT_SCHEMA_PREFIX}{tenant_id}"


class PostgresSecurityGateway(SecurityGatewayPort):
    async def verify_project_access(self, uid: str, project_id: int | None) -> SecurityResult:
        return await verify_project_access(uid, project_id)

    async def verify_four_layer_gate(
        self,
        *,
        uid: str,
        project_id: int | None,
        thread_id: str | None,
        run_id: str | None,
    ) -> SecurityResult:
        return await verify_four_layer_gate(
            uid=uid,
            project_id=project_id,
            thread_id=thread_id,
            run_id=run_id,
        )

    async def verify_run_access(
        self,
        uid: str,
        run_id: str,
        *,
        expected_project_id: int | None = None,
    ) -> SecurityResult:
        return await verify_run_access(uid, run_id, expected_project_id=expected_project_id)

    async def verify_conversation_access(
        self,
        uid: str,
        thread_id: str,
        *,
        expected_project_id: int | None = None,
    ) -> SecurityResult:
        return await verify_conversation_access(uid, thread_id, expected_project_id=expected_project_id)

    async def set_rls_user(self, uid: str) -> None:
        await set_rls_user(uid)
