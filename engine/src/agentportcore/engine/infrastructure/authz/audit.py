from __future__ import annotations

from typing import Any

# reason (authz-service 返回) → 分层归因 layer (7.9)
_LAYER_BY_REASON: dict[str, str] = {
    "unknown_user": "rbac",
    "unknown_resource_type": "rbac",
    "rebac_denied": "rebac",
    "agent_delegation_denied": "rebac",
    "spicedb_unavailable": "infra",
    "abac_denied": "abac",
    "abac_risk_tighten": "abac",
    "opa_unavailable": "abac",
    "opa_unavailable_log_only": "abac",
}


def reason_to_layer(reason: str | None) -> str:
    """把 authz-service 的 reason 映射到归因层 rbac|rebac|abac|infra.

    OPA 策略可返回自定义 reason, 统一以 ``abac_`` 前缀标识 (见 schema.OPA_POLICY),
    故前缀兜底到 abac, 避免新增策略时漏配映射被错误归因到默认层 rebac (7.9).
    """
    r = (reason or "").strip()
    if not r:
        return "rebac"
    layer = _LAYER_BY_REASON.get(r)
    if layer:
        return layer
    if r.startswith("abac_"):
        return "abac"
    return "rebac"


def _audit() -> Any:
    from agentportcore.engine.infrastructure.audit import audit_logger

    return audit_logger


def _safe(fn: Any) -> None:
    try:
        fn()
    except Exception:
        # 审计写入失败绝不影响主流程 (fail-close 语义不变)
        pass


def _persist_db(event_type: str, **kwargs: Any) -> None:
    """7.9 异步落库到 audit_logs 表; 失败静默, 绝不影响主流程 (fail-open)."""
    try:
        from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
        from agentportcore.engine.infrastructure.postgres.audit_repository import AuditRepository

        async def _write() -> None:
            try:
                await AuditRepository().insert(event_type=event_type, **kwargs)
            except Exception:
                pass

        safe_create_task(_write(), name=f"audit_db_{event_type}")
    except Exception:
        pass


def record_authz_deny(
    *,
    resource_type: str,
    resource_id: str,
    uid: str,
    action: str,
    tenant_id: str = "",
    layer: str = "rebac",
    reason: str = "",
    delegator_uid: str = "",
    acting_agent_id: str = "",
) -> None:
    def _do() -> None:
        _audit().log(
            action="authz.deny",
            resource_type=resource_type,
            resource_id=str(resource_id),
            actor_id=uid or "unknown",
            metadata={
                "layer": layer,
                "action": action,
                "tenant_id": tenant_id,
                "reason": reason,
                "delegator_uid": delegator_uid,
                "acting_agent_id": acting_agent_id,
            },
            is_security_event=True,
            persist=False,
        )

    _safe(_do)
    _persist_db(
        "authz.deny",
        tenant_id=tenant_id,
        uid=uid,
        resource_type=resource_type,
        resource_id=resource_id,
        action=action,
        result="deny",
        layer=layer,
        metadata={
            "reason": reason,
            "delegator_uid": delegator_uid,
            "acting_agent_id": acting_agent_id,
        },
    )

    # 7.4.7: 授权失败计入滑动窗口, 命中阈值升级 risk_level, 驱动 ABAC 收紧
    try:
        from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
        from agentportcore.engine.infrastructure.authz.risk_profile import (
            record_security_event,
        )
        safe_create_task(
            record_security_event(
                uid,
                event_type="authz_deny",
                tenant_id=tenant_id,
                detail={"layer": layer, "action": action, "reason": reason},
            ),
            name="risk_record_authz_deny",
        )
    except Exception:
        # 风险检测失败绝不影响授权主流程 (fail-close 语义不变)
        pass


def record_authz_grant(
    *,
    resource_type: str,
    resource_id: str,
    subject_type: str,
    subject_id: str,
    role: str,
    tenant_id: str = "",
    operator: str = "system",
) -> None:
    def _do() -> None:
        _audit().log(
            action="authz.grant",
            resource_type=resource_type,
            resource_id=str(resource_id),
            actor_id=operator,
            metadata={
                "subject_type": subject_type,
                "subject_id": subject_id,
                "role": role,
                "tenant_id": tenant_id,
            },
            is_security_event=True,
            persist=False,
        )

    _safe(_do)
    _persist_db(
        "authz.grant",
        tenant_id=tenant_id,
        uid=operator,
        resource_type=resource_type,
        resource_id=resource_id,
        result="allow",
        metadata={"subject_type": subject_type, "subject_id": subject_id, "role": role},
    )


def record_authz_revoke(
    *,
    resource_type: str,
    resource_id: str,
    subject_type: str,
    subject_id: str,
    operator: str = "system",
) -> None:
    def _do() -> None:
        _audit().log(
            action="authz.revoke",
            resource_type=resource_type,
            resource_id=str(resource_id),
            actor_id=operator,
            metadata={"subject_type": subject_type, "subject_id": subject_id},
            is_security_event=True,
            persist=False,
        )

    _safe(_do)
    _persist_db(
        "authz.revoke",
        uid=operator,
        resource_type=resource_type,
        resource_id=resource_id,
        result="allow",
        metadata={"subject_type": subject_type, "subject_id": subject_id},
    )


def record_login(
    *,
    identifier: str,
    tenant_id: str,
    success: bool,
    reason: str = "",
    uid: str = "",
    client_ip: str | None = None,
) -> None:
    def _do() -> None:
        _audit().log(
            action="auth.login_success" if success else "auth.login_failed",
            resource_type="auth",
            resource_id=tenant_id or "global",
            actor_id=uid or identifier,
            metadata={"identifier": identifier, "tenant_id": tenant_id, "reason": reason},
            client_ip=client_ip,
            is_security_event=not success,
            persist=False,
        )

    _safe(_do)
    _persist_db(
        "auth.login",
        tenant_id=tenant_id,
        uid=uid or identifier,
        action="login",
        result="success" if success else "failure",
        metadata={"identifier": identifier, "reason": reason},
        ip=client_ip,
    )


def record_key_rotation(
    *,
    target: str,
    action: str,
    actor: str | None = None,
    tenant_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """7.10 记录密钥/凭证轮换事件 (api_key / JWT kid / federation pair), 归因 layer=infra."""
    _persist_db(
        "key.rotate",
        tenant_id=tenant_id or "global",
        uid=actor,
        resource_type="secret",
        resource_id=target,
        action=action,
        result="allow",
        layer="infra",
        metadata=metadata or {},
    )


def record_mfa_change(
    *,
    uid: str,
    tenant_id: str,
    action: str,
    success: bool = True,
    detail: str = "",
    client_ip: str | None = None,
) -> None:
    """7.8.1 记录 MFA 绑定/解绑/恢复码使用等安全事件 (fail-open, 绝不影响主流程)."""

    def _do() -> None:
        _audit().log(
            action=f"mfa.{action}",
            resource_type="auth",
            resource_id=tenant_id or "global",
            actor_id=uid,
            metadata={"uid": uid, "tenant_id": tenant_id, "detail": detail},
            client_ip=client_ip,
            is_security_event=True,
            persist=False,
        )

    _safe(_do)
    _persist_db(
        f"mfa.{action}",
        tenant_id=tenant_id,
        uid=uid,
        action=action,
        result="success" if success else "failure",
        metadata={"detail": detail},
        ip=client_ip,
    )