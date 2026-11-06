from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class ExtensionPoint(Protocol):
    """扩展点标准协议，所有扩展能力实现此接口（方案 6.1）。

    通过 unified_runtime_config.extensions 配置开关启用，
    在主流程关键节点注入扩展逻辑（RAG/多模态/RBAC/文件管道等）。
    """

    name: str

    async def on_analyze(self, state: dict[str, Any]) -> dict[str, Any]:
        """Analyze 节点后调用，可注入 RAG/多模态上下文。"""
        ...

    async def on_plan(self, plan: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        """Planner 节点后调用，可修改计划。"""
        ...

    async def on_execute(self, task: dict[str, Any], result: Any) -> Any:
        """任务执行后调用，可处理结果（文件管道等）。"""
        ...

    async def on_security(self, plan: dict[str, Any], security_result: dict[str, Any]) -> dict[str, Any]:
        """SecurityGate 中调用，可增加 RBAC 等校验。"""
        ...