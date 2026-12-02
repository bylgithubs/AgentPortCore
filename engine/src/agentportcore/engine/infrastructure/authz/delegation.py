from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

# 7.18 Agent 身份与委托授权: 调用上下文携带 delegator_uid(发起用户) + acting_agent_id(执行的 Agent 实例)
# 通过 ContextVar 传递, PermissionPort 签名不变 (业务零改动); 任一缺失则走普通 user 校验 (fail-close 语义)
current_delegator_uid: ContextVar[str | None] = ContextVar("authz_delegator_uid", default=None)
current_acting_agent_id: ContextVar[str | None] = ContextVar("authz_acting_agent_id", default=None)
# 7.4 ABAC 动态属性: 当前会话是否已完成 MFA 校验, 由鉴权入口 (deps/auth) 从 token 写入,
# SDK 适配器读取后透传给 authz-service, 驱动 OPA mcp:write 等强因子策略.
current_mfa_verified: ContextVar[bool] = ContextVar("authz_mfa_verified", default=False)


def get_delegation() -> tuple[str | None, str | None]:
    return current_delegator_uid.get(), current_acting_agent_id.get()


def get_mfa_verified() -> bool:
    return bool(current_mfa_verified.get())


def set_mfa_verified(verified: bool) -> None:
    current_mfa_verified.set(bool(verified))


def has_delegation() -> bool:
    delegator, agent = get_delegation()
    return bool(delegator and agent)


@contextmanager
def delegation_context(delegator_uid: str, acting_agent_id: str) -> Iterator[None]:
    """设置委托上下文 (7.18): 两者缺一不可. 退出时恢复原值, 避免上下文泄漏到后续请求."""
    if not delegator_uid or not acting_agent_id:
        # fail-close: 上下文不完整则不设置, 调用方走普通 user 校验
        yield
        return
    token_delegator = current_delegator_uid.set(delegator_uid)
    token_agent = current_acting_agent_id.set(acting_agent_id)
    try:
        yield
    finally:
        current_delegator_uid.reset(token_delegator)
        current_acting_agent_id.reset(token_agent)


def clear_delegation() -> None:
    current_delegator_uid.set(None)
    current_acting_agent_id.set(None)
