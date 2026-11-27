from __future__ import annotations

from typing import Any

# reason (authz-service 返回) → 分层归因 layer (7.9)
_LAYER_BY_REASON: dict[str, str] = {
    "unknown_user": "rbac",
    "unknown_resource_type": "rbac",
    "rebac_denied": "rebac",
    "spicedb_unavailable": "infra",
    "abac_denied": "abac",
    "opa_unavailable": "abac",
    "opa_unavailable_log_only": "abac",
}


def reason_to_layer(reason: str | None) -> str:
    """把 authz-service 的 reason 映射到归因层 rbac|rebac|abac|infra."""
    return _LAYER_BY_REASON.get((reason or "").strip(), "rebac")


def _audit() -> Any:
    from agentportcore.engine.infrastructure.audit import audit_logger

    return audit_logger


def _safe(fn: Any) -> None:
    try:
        fn()
    except Exception:
        # 审计写入失败绝不影响主流程 (fail-close 语义不变)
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
            },
            is_security_event=True,
        )

    _safe(_do)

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
        )

    _safe(_do)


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
        )

    _safe(_do)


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
        )

    _safe(_do)
