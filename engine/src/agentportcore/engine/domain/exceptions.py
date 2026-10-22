"""AgentPortCore 异常分层体系

四层分类：
- InfrastructureError：基础设施错误（数据库、网络、LLM Provider、Redis 等）
  - Retryable：可重试，框架自动重试
  - NonRetryable：不可重试，快速失败
- SecurityError：安全闸门错误（RLS、四层安全、工具副作用检测）
- DomainError：领域业务错误（配额、Agent能力匹配、DAG规划）
  - 多为业务层上抛，由上层决定处理
- PlatformError：平台级逻辑错误（内部不一致、状态机违规）
"""

from __future__ import annotations

from typing import Any


class AgentPortCoreError(Exception):
    """AgentPortCore 异常基类。所有自定义异常都应继承此类。"""

    def __init__(self, message: str = "", *, code: str | None = None, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.code = code or self.__class__.__name__
        self.details = details or {}


# ── Infrastructure 层 ────────────────────────────────────


class InfrastructureError(AgentPortCoreError):
    """基础设施层异常基类"""


class RetryableInfrastructureError(InfrastructureError):
    """可重试的基础设施错误。框架应该用指数退避自动重试。"""

    def __init__(
        self,
        message: str = "",
        *,
        max_retries: int = 3,
        initial_delay: float = 1.0,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message, code=code, details=details)
        self.max_retries = max_retries
        self.initial_delay = initial_delay


class NonRetryableInfrastructureError(InfrastructureError):
    """不可重试的基础设施错误。应该快速失败。"""


class DatabaseError(InfrastructureError):
    """数据库错误"""


class LLMProviderError(InfrastructureError):
    """LLM Provider 调用错误"""

    def __init__(self, message: str = "", *, provider: str | None = None, **kwargs):
        super().__init__(message, **kwargs)
        self.provider = provider


class RateLimitError(RetryableInfrastructureError, LLMProviderError):
    """LLM Provider 限流（HTTP 429），自动重试"""

    def __init__(self, message: str = "", *, retry_after: float | None = None, **kwargs):
        super().__init__(message, max_retries=5, **kwargs)
        self.retry_after = retry_after


# ── Security 层 ──────────────────────────────────────────


class SecurityError(AgentPortCoreError):
    """安全相关错误基类"""


class AccessDeniedError(SecurityError):
    """四层安全闸门访问拒绝"""


class ToolPolicyViolationError(SecurityError):
    """工具调用违反安全策略"""


class RLSError(SecurityError):
    """行级安全策略相关错误"""


# ── Domain 层 ───────────────────────────────────────────


class DomainError(AgentPortCoreError):
    """领域业务错误基类"""


class QuotaExceededError(DomainError):
    """租户配额超限"""

    def __init__(self, message: str = "", *, resource: str | None = None, **kwargs):
        super().__init__(message, **kwargs)
        self.resource = resource


class AgentCapabilityError(DomainError):
    """Agent 能力不匹配"""


class DAGPlanningError(DomainError):
    """DAG 规划/重规划失败"""


# ── Platform 层 ──────────────────────────────────────────


class PlatformError(AgentPortCoreError):
    """平台级逻辑错误（内部不一致）"""


class InvalidStateTransitionError(PlatformError):
    """状态机违规转换"""


class LeaseError(PlatformError):
    """分布式租约相关错误"""
