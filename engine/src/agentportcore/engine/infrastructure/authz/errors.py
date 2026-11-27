from __future__ import annotations


class AuthzError(Exception):
    """authz-service 链路异常基类."""


class AuthzUpstreamError(AuthzError):
    """上游 (SpiceDB / OPA) 不可用或返回错误 — 调用方应 fail-close."""


class AuthzShadowMismatch(AuthzError):
    """影子验证: PG 与 authz-service 结果不一致 (仅告警, 不影响主路径)."""
