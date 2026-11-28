from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.value_objects.roles import is_at_least, system_action_allowed
from agentportcore.engine.infrastructure.authz.errors import AuthzUpstreamError
from agentportcore.engine.infrastructure.authz.opa_client import OPAClient
from agentportcore.engine.infrastructure.authz.schema import build_relationship
from agentportcore.engine.infrastructure.authz.spicedb_client import PERMISSION_HAS, SpiceDBClient
from loguru import logger

from .user_resolver import UserIdentity, UserResolver

# 映射到 SpiceDB Schema 中声明的资源类型 (7.3.7)
_SCHEMA_RESOURCE_TYPES = {
    "kb", "project", "agent_instance", "tool", "skill", "sandbox", "mcp", "minio",
}


class AuthzService:
    """授权决策管线: RBAC(users.role) → ReBAC(SpiceDB) → ABAC(OPA).

    端口协议不变, 所有决策在此服务内完成; 任一上游异常 fail-close (拒绝).
    """

    def __init__(
        self,
        spicedb: SpiceDBClient,
        opa: OPAClient,
        user_resolver: UserResolver,
        *,
        default_abac_mode: str = "off",
    ) -> None:
        self._spicedb = spicedb
        self._opa = opa
        self._resolve = user_resolver
        self._default_abac_mode = default_abac_mode

    # ── 系统级 / 租户级 (RBAC, 与 PG 适配器行为对齐) ────────────
    @staticmethod
    def _authorize_tenant(identity: UserIdentity, target_tenant_id: str, action: str) -> bool:
        if is_at_least(identity.role, "support"):
            return system_action_allowed(action, identity.role)
        if identity.tenant_id != target_tenant_id:
            return False
        return system_action_allowed(action, identity.role)

    async def system_check(self, uid: str, action: str) -> dict[str, Any]:
        identity = await self._resolve(uid)
        if not identity or not identity.is_active:
            return {"allow": False, "reason": "unknown_user"}
        return {"allow": system_action_allowed(action, identity.role), "reason": ""}

    # ── ABAC (7.4 / 7.16.4) ────────────────────────────────────
    async def _apply_abac(
        self,
        allow: bool,
        identity: UserIdentity,
        resource_type: str,
        resource_id: str,
        action: str,
        abac_mode: str,
        *,
        delegator_uid: str = "",
        acting_agent_id: str = "",
        mfa_verified: bool = False,
    ) -> dict[str, Any]:
        mode = abac_mode or self._default_abac_mode
        if mode == "off":
            return {"allow": allow, "reason": ""}
        if not allow:
            return {"allow": False, "reason": "rebac_denied"}
        # 7.4.7: 风险画像收紧门在 authz-service 内闭环 (切流后 engine 侧不重复叠加)
        risk_level = "low"
        try:
            from agentportcore.engine.infrastructure.authz.risk_profile import (
                abac_risk_gate,
                get_risk_level,
            )

            risk_level = await get_risk_level(identity.uid, tenant_id=identity.tenant_id)
            if not await abac_risk_gate(
                uid=identity.uid, action=action, resource_type=resource_type,
                tenant_id=identity.tenant_id, mode=mode,
            ):
                return {"allow": False, "reason": "abac_risk_tighten"}
        except Exception as exc:
            logger.debug(f"[authz] risk gate skipped (degrade low): {exc}")
        classification = "internal"
        try:
            from agentportcore.engine.infrastructure.authz.risk_profile import (
                get_resource_classification,
            )

            classification = await get_resource_classification(resource_type, resource_id)
        except Exception as exc:
            logger.debug(f"[authz] classification lookup skipped (degrade internal): {exc}")
        input_data = {
            "subject": {
                "uid": identity.uid,
                "role": identity.role,
                "tenant_id": identity.tenant_id,
                "risk_level": risk_level,
                "mfa_verified": bool(mfa_verified),
            },
            "resource": {
                "type": resource_type,
                "id": resource_id,
                "classification": classification,
            },
            "action": f"{resource_type}:{action}",
            "context": {
                "delegator_uid": delegator_uid,
                "acting_agent_id": acting_agent_id,
            },
            "env": {"mode": mode},
        }
        try:
            result = await self._opa.evaluate(input_data)
        except AuthzUpstreamError as exc:
            logger.error(f"[authz] ABAC opa unavailable: {exc}")
            if mode == "enforce":
                return {"allow": False, "reason": "opa_unavailable"}
            return {"allow": True, "reason": "opa_unavailable_log_only"}
        if not result.get("allow", True):
            reason = result.get("reason") or "abac_denied"
            if mode == "enforce":
                logger.warning(f"[authz] ABAC enforce deny: {reason} input={input_data}")
                return {"allow": False, "reason": reason}
            logger.warning(f"[authz] ABAC log_only would deny: {reason} input={input_data}")
        return {"allow": True, "reason": ""}

    # ── 主决策 ─────────────────────────────────────────────────
    async def check(
        self,
        resource_type: str,
        resource_id: str,
        uid: str,
        action: str,
        *,
        tenant_id: str = "",
        group_ids: list[str] | None = None,
        abac_mode: str = "",
        acting_agent_id: str = "",
        mfa_verified: bool = False,
    ) -> dict[str, Any]:
        identity = await self._resolve(uid)
        if not identity or not identity.is_active:
            return {"allow": False, "reason": "unknown_user"}

        # 7.18 委托模式: acting_agent_id 存在时, uid 即 delegator_uid, 执行两步 ReBAC 校验
        if acting_agent_id:
            return await self._check_with_delegation(
                resource_type, resource_id, uid, action, acting_agent_id,
                identity, tenant_id, abac_mode, mfa_verified=mfa_verified,
            )

        if resource_type == "system":
            allowed = system_action_allowed(action, identity.role)
            return await self._apply_abac(
                allowed, identity, resource_type, resource_id, action, abac_mode,
                mfa_verified=mfa_verified,
            )
        if resource_type == "tenant":
            allowed = self._authorize_tenant(identity, resource_id, action)
            return await self._apply_abac(
                allowed, identity, resource_type, resource_id, action, abac_mode,
                mfa_verified=mfa_verified,
            )

        if resource_type not in _SCHEMA_RESOURCE_TYPES:
            logger.warning(f"[authz] unknown resource_type, fail-close: {resource_type}")
            return {"allow": False, "reason": "unknown_resource_type"}

        try:
            ship = await self._spicedb.check(
                resource_type, resource_id, action, "user", uid
            )
            allowed = ship == PERMISSION_HAS
        except AuthzUpstreamError as exc:
            logger.error(f"[authz] spicedb check fail-close: {exc}")
            return {"allow": False, "reason": "spicedb_unavailable"}
        # 组递归: 用户所属 group (group_ids) 展开祖先链, 逐个校验资源是否授予
        # group#inherited_member, 与 PostgresPermissionAdapter 行为对齐.
        # group_ids 数据源自 group_members (SCIM 同步), 由鉴权入口解析后传入.
        if not allowed and group_ids:
            allowed = await self._check_group_ancestors(
                resource_type, resource_id, action, group_ids, tenant_id
            )
        return await self._apply_abac(
            allowed, identity, resource_type, resource_id, action, abac_mode,
            mfa_verified=mfa_verified,
        )

    async def _check_group_ancestors(
        self,
        resource_type: str,
        resource_id: str,
        action: str,
        group_ids: list[str],
        tenant_id: str,
    ) -> bool:
        """组祖先链校验: 资源授予任一祖先组的 inherited_member 即放行.

        与 PostgresPermissionAdapter._resolve_user_roles 的组分支行为对齐.
        祖先解析或 SpiceDB 异常均 fail-close (不静默放行).
        """
        ancestor_ids: list[str] = []
        for gid in group_ids:
            ancestor_ids.extend(await self._group_ancestor_ids(gid, tenant_id))
        for gid in dict.fromkeys(ancestor_ids):
            ship = await self._spicedb.check(
                resource_type, resource_id, action, "group", gid,
                subject_relation="inherited_member",
            )
            if ship == PERMISSION_HAS:
                return True
        return False

    @staticmethod
    async def _group_ancestor_ids(group_id: str, tenant_id: str) -> list[str]:
        if not group_id:
            return []
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.permission_adapter import (
            PostgresPermissionAdapter,
        )

        try:
            async with db_manager.read_session() as db:
                return await PostgresPermissionAdapter._resolve_group_ancestor_ids(
                    db, group_id, tenant_id
                )
        except Exception as exc:
            logger.debug(f"[authz] group ancestor resolve skipped: {exc}")
            return []

    async def _check_with_delegation(
        self,
        resource_type: str,
        resource_id: str,
        delegator_uid: str,
        action: str,
        acting_agent_id: str,
        identity: UserIdentity,
        tenant_id: str,
        abac_mode: str,
        mfa_verified: bool = False,
    ) -> dict[str, Any]:
        """7.18 委托两步校验:
        第一步 delegator_uid 对 agent_instance 有 invoke;
        第二步 agent_instance 对目标资源有 action; 均通过后叠加 ABAC (subject=delegator).
        任一上游异常 fail-close.
        """
        if resource_type == "system":
            allowed = system_action_allowed(action, identity.role)
            return await self._apply_abac(
                allowed, identity, resource_type, resource_id, action, abac_mode,
                delegator_uid=delegator_uid, acting_agent_id=acting_agent_id,
                mfa_verified=mfa_verified,
            )
        if resource_type == "tenant":
            allowed = self._authorize_tenant(identity, resource_id, action)
            return await self._apply_abac(
                allowed, identity, resource_type, resource_id, action, abac_mode,
                delegator_uid=delegator_uid, acting_agent_id=acting_agent_id,
                mfa_verified=mfa_verified,
            )
        if resource_type not in _SCHEMA_RESOURCE_TYPES:
            logger.warning(f"[authz] unknown resource_type, fail-close: {resource_type}")
            return {"allow": False, "reason": "unknown_resource_type"}

        try:
            # 第一步: 用户能 invoke 这个 Agent
            step1 = await self._spicedb.check(
                "agent_instance", acting_agent_id, "invoke", "user", delegator_uid
            )
            if step1 != PERMISSION_HAS:
                logger.warning(
                    f"[authz] delegation step1 deny: delegator={delegator_uid} "
                    f"agent={acting_agent_id} resource={resource_type}:{resource_id}"
                )
                return {"allow": False, "reason": "agent_delegation_denied"}
            # 第二步: Agent 被授权访问目标资源 (7.3.4 agent 主体关系)
            step2 = await self._spicedb.check(
                resource_type, resource_id, action, "agent_instance", acting_agent_id
            )
            allowed = step2 == PERMISSION_HAS
        except AuthzUpstreamError as exc:
            logger.error(f"[authz] spicedb delegation check fail-close: {exc}")
            return {"allow": False, "reason": "spicedb_unavailable"}
        return await self._apply_abac(
            allowed, identity, resource_type, resource_id, action, abac_mode,
            delegator_uid=delegator_uid, acting_agent_id=acting_agent_id,
            mfa_verified=mfa_verified,
        )

    async def bulk_check(
        self,
        resource_type: str,
        resource_ids: list[str],
        uid: str,
        action: str,
        *,
        tenant_id: str = "",
        group_ids: list[str] | None = None,
        abac_mode: str = "",
        acting_agent_id: str = "",
        mfa_verified: bool = False,
    ) -> dict[str, Any]:
        allowed: list[str] = []
        for rid in resource_ids:
            r = await self.check(
                resource_type, rid, uid, action,
                tenant_id=tenant_id, group_ids=group_ids, abac_mode=abac_mode,
                acting_agent_id=acting_agent_id, mfa_verified=mfa_verified,
            )
            if r.get("allow"):
                allowed.append(rid)
        return {"allowed": allowed}

    # ── 关系写入 (grant / revoke) ───────────────────────────────
    async def grant(
        self,
        resource_type: str,
        resource_id: str,
        subject_type: str,
        subject_id: str,
        role: str,
    ) -> None:
        rel = build_relationship(resource_type, resource_id, role, subject_type, subject_id)
        await self._spicedb.write_relationships(writes=[rel])

    async def revoke(
        self,
        resource_type: str,
        resource_id: str,
        subject_type: str,
        subject_id: str,
    ) -> None:
        deletes = [
            build_relationship(resource_type, resource_id, r, subject_type, subject_id)
            for r in ("owner", "member", "viewer")
        ]
        await self._spicedb.write_relationships(deletes=deletes)

    # ── 查询 ───────────────────────────────────────────────────
    async def list_permissions(self, resource_type: str, resource_id: str) -> list[dict]:
        rels = await self._spicedb.read_relationships(resource_type, resource_id)
        out: list[dict] = []
        for rel in rels:
            subj = rel.get("subject", {}).get("object", {})
            out.append({
                "resource_type": rel.get("resource", {}).get("objectType", resource_type),
                "resource_id": rel.get("resource", {}).get("objectId", resource_id),
                "subject_type": subj.get("objectType", ""),
                "subject_id": subj.get("objectId", ""),
                "role": rel.get("relation", ""),
            })
        return out

    async def user_access(
        self, uid: str, resource_type: str, tenant_id: str
    ) -> list[dict]:
        rels = await self._spicedb.read_relationships(
            resource_type, subject_type="user", subject_id=uid
        )
        out: list[dict] = []
        for rel in rels:
            out.append({
                "resource_type": resource_type,
                "resource_id": rel.get("resource", {}).get("objectId", ""),
                "role": rel.get("relation", "viewer"),
            })
        return out