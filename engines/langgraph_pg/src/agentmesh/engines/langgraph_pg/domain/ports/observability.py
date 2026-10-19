from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class ObservabilityPort(Protocol):
    """统一日志/追踪/指标抽象。"""

    def start_span(self, name: str, attributes: dict[str, Any] | None = None) -> Any: ...

    def incr_metric(self, name: str, value: float = 1.0, labels: dict[str, str] | None = None) -> None: ...

    def log(self, level: str, message: str, **kwargs) -> None: ...
