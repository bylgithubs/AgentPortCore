from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.value_objects.roles import is_at_least, system_action_allowed
from agentportcore.engine.infrastructure.authz.errors import AuthzUpstreamError
from agentportcore.engine.infrastructure.authz.opa_client import OPAClient
from agentportcore.engine.infrastructure.authz.spicedb_client import PERMISSION_HAS, SpiceDBClient
from loguru import logger

from .user_resolver import UserIdentity, UserResolver

# 映射到 SpiceDB Schema 中声明的资源类型 (7.3.7)
_SCHEMA_RESOURCE_TYPES = {
    "kb", "project", "agent_instance", "tool", "skill", "sandbox", "mcp", "minio",
}


def _relationship(rt: str, rid: str, relation: str, st: str, sid: str) -> dict[str, Any]:
    return {
        "relationship": {
            "resource": {"objectType": rt, "objectId": str(rid)},
            "relation": relation,
            "subject": {"object": {"objectType": st, "objectId": str(sid)}},
        }
    }


def _relationship_filter(
    rt: str, rid: str, relation: str, st: str, sid: str
) -> dict[str, Any]:
    return {
        "relationshipFilter": {
            "resourceType": rt,
            "optionalResourceId": str(rid),
            "relation": relation,
            "optionalSubjectFilter": {
                "subjectType": st,
                "optionalSubjectId": str(sid),
            },
        }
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
    ) -> dict[str, Any]:
        mode = abac_mode or self._default_abac_mode
        if mode == "off":
            return {"allow": allow, "reason": ""}
        if not allow:
            return {"allow": False, "reason": "rebac_denied"}
        input_data = {
            "subject": {
                "uid": identity.uid,
                "role": identity.role,
                "tenant_id": identity.tenant_id,
                "risk_level": "normal",
                "mfa_verified": True,
            },
            "resource": {
                "type": resource_type,
                "id": resource_id,
                "classification": "standard",
            },
            "action": f"{resource_type}:{action}",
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
        department_id: str = "",
        abac_mode: str = "",
    ) -> dict[str, Any]:
        identity = await self._resolve(uid)
        if not identity or not identity.is_active:
            return {"allow": False, "reason": "unknown_user"}

        if resource_type == "system":
            allowed = system_action_allowed(action, identity.role)
            return await self._apply_abac(
                allowed, identity, resource_type, resource_id, action, abac_mode
            )
        if resource_type == "tenant":
            allowed = self._authorize_tenant(identity, resource_id, action)
            return await self._apply_abac(
                allowed, identity, resource_type, resource_id, action, abac_mode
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
        return await self._apply_abac(
            allowed, identity, resource_type, resource_id, action, abac_mode
        )

    async def bulk_check(
        self,
        resource_type: str,
        resource_ids: list[str],
        uid: str,
        action: str,
        *,
        tenant_id: str = "",
        department_id: str = "",
        abac_mode: str = "",
    ) -> dict[str, Any]:
        allowed: list[str] = []
        for rid in resource_ids:
            r = await self.check(
                resource_type, rid, uid, action,
                tenant_id=tenant_id, department_id=department_id, abac_mode=abac_mode,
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
        rel = _relationship(resource_type, resource_id, role, subject_type, subject_id)
        await self._spicedb.write_relationships(writes=[rel])

    async def revoke(
        self,
        resource_type: str,
        resource_id: str,
        subject_type: str,
        subject_id: str,
    ) -> None:
        filters = [
            _relationship_filter(resource_type, resource_id, r, subject_type, subject_id)
            for r in ("owner", "member", "viewer")
        ]
        await self._spicedb.write_relationships(deletes=filters)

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
