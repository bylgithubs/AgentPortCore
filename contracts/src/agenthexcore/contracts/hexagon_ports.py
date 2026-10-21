"""三层六边形架构双核心 6+5 端口组统一 Protocol 契约。

此文件是 Layer 2 Application → Layer 3 Domain 以及 Core 内部双核心之间的唯一 Port 契约源。
Application 层和 Dynamic Core 必须 import 此文件中的 Protocol 访问稳定域能力；
禁止直连 domain/stable/services 或 domain/dynamic/services.

Stable Core (稳定域 — 季度/年度级变化):
  6 端口组: PermissionPort | QuotaPort | ConsistencyPort | DataModelPort | EngineServicePort | ToolRiskPort
  + CoreFacadePort 聚合门面

Dynamic Core (动态域 — 周/日/运行时变化):
  4 端口组: PlanningPort | DynamicCollaborationPort | SemanticPort | InterventionPort
  + DynamicPortBundlePort 聚合门面
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

# ── Stable Core 6 Port Groups ──────────────────────────────────────────────


@runtime_checkable
class PermissionPort(Protocol):
    def check(self, subject: str, action: str, resource: str) -> bool: ...
    def set_role(self, subject: str, role: str) -> None: ...


@runtime_checkable
class QuotaPort(Protocol):
    async def check(self, agent_slug: str, cost: int = 1) -> bool: ...
    async def consume(self, agent_slug: str, cost: int = 1) -> None: ...
    async def check_multi_dimension(
        self,
        agent_slug: str,
        *,
        tokens: int = 0,
        calls: int = 1,
        duration_s: float = 0.0,
        concurrency: int = 1,
    ) -> dict[str, bool]: ...
    async def get_status(self, agent_slug: str) -> dict[str, Any]: ...


@runtime_checkable
class ConsistencyPort(Protocol):
    async def acquire_lease(self, resource: str, holder: str, ttl: float) -> bool: ...
    async def release_lease(self, resource: str, holder: str) -> None: ...


@runtime_checkable
class DataModelPort(Protocol):
    async def get(self, model: str, key: str) -> Any: ...
    async def save(self, model: str, key: str, data: Any) -> None: ...
    async def delete(self, model: str, key: str) -> bool: ...
    async def list(self, model: str, limit: int = 50) -> list[Any]: ...
    async def query(self, model: str, filter_expr: dict[str, Any] | None = None) -> list[Any]: ...


@runtime_checkable
class EngineServicePort(Protocol):
    async def route(self, engine_type: str, **kwargs: Any) -> Any: ...


@runtime_checkable
class ToolRiskPort(Protocol):
    def assess_tool(self, tool_name: str, tool_args: dict | None = None) -> Any: ...


@runtime_checkable
class CoreFacadePort(Protocol):
    """Stable Core 唯一对外 Facade — 6 端口组的聚合门面。"""

    @property
    def permission(self) -> PermissionPort: ...
    @property
    def quota(self) -> QuotaPort: ...
    @property
    def consistency(self) -> ConsistencyPort: ...
    @property
    def data_model(self) -> DataModelPort: ...
    @property
    def engine_service(self) -> EngineServicePort: ...
    @property
    def tool_risk(self) -> ToolRiskPort: ...


# ── Dynamic Core 4 Port Groups ──────────────────────────────────────────────


@runtime_checkable
class PlanningPort(Protocol):
    async def build_graph(self, intent: str, available_agents: list[dict[str, Any]]) -> Any: ...
    async def execute_plan(self, plan: Any, context: dict[str, Any]) -> dict[str, Any]: ...
    async def replan(self, session_id: str, failed_node_id: str, reason: str) -> Any: ...


@runtime_checkable
class DynamicCollaborationPort(Protocol):
    async def route_federation(self, task: str, engine_type: str | None = None) -> Any: ...
    async def wave_execute(self, dag_plan: Any, context: dict[str, Any]) -> list[Any]: ...
    async def weighted_consensus(self, proposals: list[dict[str, Any]], weights: dict[str, float]) -> float: ...
    async def execute_via_deepagents(self, user_input: str, subtasks: list[dict[str, Any]], agents: list[dict[str, Any]], max_depth: int = 5, timeout_s: float = 120.0) -> Any: ...


@runtime_checkable
class SemanticPort(Protocol):
    async def classify_intent(self, user_input: str) -> str: ...
    async def decompose(self, user_input: str) -> list[dict[str, Any]]: ...
    async def match_agents(self, subtask: dict[str, Any], agents: list[dict[str, Any]]) -> list[dict[str, Any]]: ...


@runtime_checkable
class InterventionPort(Protocol):
    async def request_human(self, node_id: str, reason: str) -> dict[str, Any]: ...
    async def request_clarification(self, question: str, context: dict[str, Any]) -> str: ...
    async def evaluate(self, output: Any, level: str = "l1") -> dict[str, Any]: ...


@runtime_checkable
class DynamicPortBundlePort(Protocol):
    """Dynamic Core 统一端口包 — 4 端口组的聚合门面。"""

    @property
    def planning(self) -> PlanningPort: ...
    @property
    def collaboration(self) -> DynamicCollaborationPort: ...
    @property
    def semantic(self) -> SemanticPort: ...
    @property
    def intervention(self) -> InterventionPort: ...


__all__ = [
    "ConsistencyPort",
    "CoreFacadePort",
    "DataModelPort",
    "DynamicCollaborationPort",
    "DynamicPortBundlePort",
    "EngineServicePort",
    "InterventionPort",
    "PermissionPort",
    "PlanningPort",
    "QuotaPort",
    "SemanticPort",
    "ToolRiskPort",
]