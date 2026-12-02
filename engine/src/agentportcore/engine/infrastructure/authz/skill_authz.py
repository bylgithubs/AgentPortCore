from __future__ import annotations

from loguru import logger


def _adapter():
    from agentportcore.engine.infrastructure.postgres.permission_adapter import (
        get_permission_adapter,
    )

    return get_permission_adapter()


def _fail_open() -> bool:
    """与 get_permission_adapter 一致的 dev_fail_open 决策 (prod 强制 fail-close)."""
    try:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        return s.app_env != "prod" and getattr(s, "dev_fail_open", False)
    except Exception:
        return False


async def ensure_skill_grants(skill_id: str, owner_uid: str, tenant_id: str) -> None:
    """skill 注册时写入 ReBAC tuple (7.3.2 skill 资源接入统一授权).

    - skill#owner@user:<owner_uid>   注册者可管理/调用
    - skill#member@tenant:<tenant>   同租户成员可调用 (skill.invoke = owner+member+...)
    幂等: grant 内部先查 ResourcePermission, 已存在则更新 role, 不重复写.
    """
    if not skill_id or not owner_uid:
        return
    tenant = tenant_id or "global"
    try:
        adapter = _adapter()
        await adapter.grant("skill", skill_id, "user", owner_uid, "owner", tenant_id=tenant)
        await adapter.grant("skill", skill_id, "tenant", tenant, "member", tenant_id=tenant)
    except Exception as exc:
        logger.warning(f"[authz] ensure_skill_grants failed skill={skill_id}: {exc}")


async def authorize_skill_invoke(skill_id: str, uid: str, tenant_id: str) -> bool:
    """运行时 skill 调用鉴权: 走统一 PermissionPort (fail-close, dev_fail_open 兜底)."""
    if not skill_id or not uid:
        return False
    try:
        return await _adapter().authorize(
            "skill", skill_id, uid, action="invoke", tenant_id=tenant_id or "global"
        )
    except Exception as exc:
        logger.warning(f"[authz] authorize_skill_invoke failed skill={skill_id} uid={uid}: {exc}")
        # 基础设施异常: dev_fail_open 放行; prod fail-close 拒绝
        return _fail_open()


async def backfill_existing_skills_grants() -> int:
    """启动期回填: 为 agent_skills 中尚无授权 tuple 的存量 skill 写入 tenant 成员 grant.

    幂等: 跳过已有任意 ResourcePermission 的 skill_id. 保证运行时过滤不回归 dev (7.3.2).
    返回回填数量.
    """
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentSkill, ResourcePermission
        from sqlalchemy import select

        adapter = _adapter()
        backfilled = 0
        async with db_manager.read_session() as db:
            rows = (await db.execute(select(AgentSkill.skill_id))).scalars().all()
        for sid in rows:
            if not sid:
                continue
            async with db_manager.read_session() as db:
                exists = (
                    await db.execute(
                        select(ResourcePermission.id).where(
                            ResourcePermission.resource_type == "skill",
                            ResourcePermission.resource_id == sid,
                        ).limit(1)
                    )
                ).first()
            if exists is not None:
                continue
            await adapter.grant("skill", sid, "tenant", "global", "member", tenant_id="global")
            backfilled += 1
        if backfilled:
            logger.info(f"[authz] backfilled skill grants for {backfilled} existing skills")
        return backfilled
    except Exception as exc:
        logger.warning(f"[authz] backfill_existing_skills_grants skipped: {exc}")
        return 0


async def filter_authorized_skills(
    skill_ids: list[str] | None, uid: str | None, tenant_id: str
) -> list[str] | None:
    """从解析出的 skill 列表中过滤出当前用户可调用的子集 (运行时收敛到统一端口)."""
    if not skill_ids:
        return skill_ids
    if not uid:
        return skill_ids
    allowed: list[str] = []
    for sid in skill_ids:
        if await authorize_skill_invoke(sid, uid, tenant_id):
            allowed.append(sid)
        else:
            logger.info(f"[authz] skill invoke denied for uid={uid}: skill={sid}")
    return allowed


async def bind_skills_to_agent(
    agent_instance_id: str | None, skill_ids: list[str] | None, tenant_id: str
) -> None:
    """写入 agent_instance#bound_skill@skill, 让 agent_instance.use_skill 推理链生效.

    仅在已知 agent_instance_id 时生效 (best-effort); 无 id 时跳过, 不影响
    skill#member@tenant 直连授权链路.
    """
    if not agent_instance_id or not skill_ids:
        return
    try:
        adapter = _adapter()
        for sid in skill_ids:
            await adapter.grant(
                "agent_instance", agent_instance_id, "skill", sid, "bound_skill",
                tenant_id=tenant_id or "global",
            )
    except Exception as exc:
        logger.warning(
            f"[authz] bind_skills_to_agent failed agent={agent_instance_id}: {exc}"
        )
