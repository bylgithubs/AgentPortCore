"""双核心六边形架构（DCHA）Layer 0 跨包契约 — 6+4 端口组统一 Protocol。

架构命名：短名「双核心六边形架构」(DCHA)，别名「双核心端口-适配器架构」，
全名「契约优先的双核心六边形架构」(CFDCHA)。

层编号约定（数字越小越基础/越被依赖，Layer 0 = 地基）：
  Layer 4 = 产品消费层（apps/product_a、frontend）
  Layer 3 = 适配器层（server/ agents/ interfaces/ infrastructure/ protocol/ adapters/）
  Layer 2 = 应用门面层（application/、apps/product_b/facade.py）
  Layer 1 = 领域核心层（domain/stable/、domain/dynamic/、domain/ports/）
  Layer 0 = 跨包契约层（contracts/ + shared/）← 本文件所在层

此文件是 **Layer 2 Application → Layer 1 Domain Core** 跨层精简契约。
Application 层 (EngineOrchestrator) 必须 import 此文件中的 Protocol；
禁止直连 domain/stable/services 或 domain/dynamic/services。

细粒度完整方法（如 PlanningPort.get_plan_state/insert_step、
CollaborationPort.start_bounded_collaboration、InterventionPort.get_execution_trace）
定义在 `engine.domain.dynamic.ports.port_groups.py`（Core 内部完整接口）。
Router/Adapter 层通过 domain.dynamic re-export (get_dynamic_bundle) 拿到完整端口实例。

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
    async def list(self, model: str, limit: int = 50) -> list[Any]: ...  # type: ignore[valid-type]
    async def query(self, model: str, filter_expr: dict[str, Any] | None = None) -> list[Any]: ...  # type: ignore[valid-type]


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
    """Planning 端口组 — DAG 计划生命周期管理。

    粗粒度: build_graph / execute_plan / replan
    细粒度: 节点级 CRUD + 单节点执行控制 + 拓扑重算
    """

    async def build_graph(self, intent: str, available_agents: list[dict[str, Any]]) -> Any: ...
    async def execute_plan(self, plan: Any, context: dict[str, Any]) -> dict[str, Any]: ...
    async def replan(self, session_id: str, failed_node_id: str, reason: str) -> Any: ...

    # ── 细粒度: 节点 CRUD ──
    def replace_step(self, plan_id: str, step_id: str, new_agent: str, new_prompt: str, new_mode: str | None = None) -> bool: ...
    def insert_step(self, plan_id: str, after_step_id: str, new_step_id: str, agent: str, prompt: str, depends_on: list[str] | None = None) -> bool: ...
    def delete_step(self, plan_id: str, step_id: str) -> bool: ...
    def reorder_steps(self, plan_id: str, new_order: list[str]) -> bool: ...

    # ── 细粒度: 单节点执行控制 ──
    async def execute_step(self, plan_id: str, step_id: str, *, block: bool = True, context: dict[str, Any] | None = None) -> dict[str, Any] | str: ...
    def get_step_status(self, plan_id: str, step_id: str) -> dict[str, Any]: ...
    async def wait_step(self, plan_id: str, step_id: str, timeout_s: float = 300.0) -> dict[str, Any]: ...
    async def cancel_step(self, plan_id: str, step_id: str) -> bool: ...
    def mark_step(self, plan_id: str, step_id: str, status: str, result: Any = None, error: str | None = None) -> bool: ...

    # ── 细粒度: 拓扑重算 ──
    def recompute_waves(self, plan_id: str) -> list[list[str]]: ...

    # ── 计划查询 ──
    def list_plans(self, status: str | None = None, complexity: str | None = None, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]: ...
    def get_plan_detail(self, plan_id: str) -> dict[str, Any] | None: ...
    def cleanup(self, plan_id: str, thread_id: str | None = None) -> None: ...


@runtime_checkable
class NativePlannerPort(Protocol):
    """Phase 6: LLM 原生规划器 Port — PlannerAgent 从零生成拓扑合法 DAG Plan."""

    async def plan(
        self,
        user_query: str,
        *,
        available_agents: list[dict[str, Any]] | None = None,
        complexity_level: str | None = None,
    ) -> Any: ...

    async def plan_with_baseline(
        self,
        user_query: str,
        baseline_plan: Any | None,
        *,
        similarity: float | None = None,
        available_agents: list[dict[str, Any]] | None = None,
    ) -> Any: ...


@runtime_checkable
class DynamicCollaborationPort(Protocol):
    """DynamicCollaboration 端口组 — 执行模式分发 + 协作/联邦路由。

    核心: ExecutionMode 作为 DagNode 执行策略（融合方案原则 P1）
    """

    # ── 协作/联邦路由 ──
    async def route_federation(self, task: str, engine_type: str | None = None) -> Any: ...
    async def wave_execute(self, dag_plan: Any, context: dict[str, Any]) -> list[Any]: ...
    async def weighted_consensus(self, proposals: list[dict[str, Any]], weights: dict[str, float]) -> float: ...
    async def execute_via_deepagents(self, user_input: str, subtasks: list[dict[str, Any]], agents: list[dict[str, Any]], max_depth: int = 5, timeout_s: float = 120.0) -> Any: ...

    # ── ExecutionMode 模式入口 (融合方案 M3) ──
    async def execute_isolated(self, node: Any, parent_thread_id: str, context: dict[str, Any]) -> dict[str, Any]: ...
    async def execute_collaborative(self, node: Any, session: Any, context: dict[str, Any]) -> dict[str, Any]: ...
    async def execute_handoff(self, node: Any, session: Any, context: dict[str, Any]) -> dict[str, Any]: ...
    async def execute_conditional(self, node: Any, session: Any, context: dict[str, Any]) -> dict[str, Any]: ...
    async def execute_federated(self, node: Any, session: Any, context: dict[str, Any]) -> dict[str, Any]: ...


@runtime_checkable
class SemanticPort(Protocol):
    async def classify_intent(self, user_input: str) -> str: ...
    async def decompose(self, user_input: str) -> list[dict[str, Any]]: ...
    async def match_agents(self, subtask: dict[str, Any], agents: list[dict[str, Any]]) -> list[dict[str, Any]]: ...


@runtime_checkable
class InterventionPort(Protocol):
    """干预接入 Port 组 — 精简跨层契约（完整版见 port_groups.py）。

    包含基础人工干预方法 + eval_engine 三层评审端点。
    """

    # ── 基础人工干预 ──
    async def request_human(self, node_id: str, reason: str) -> dict[str, Any]: ...
    async def request_clarification(self, question: str, context: dict[str, Any]) -> str: ...
    async def evaluate(self, output: Any, level: str = "l1") -> dict[str, Any]: ...

    # ── Eval Engine 三层评审 ──
    async def evaluate_l1_rules(
        self, suite_id: str, run_output: Any, run_id: str = "", llm_judge: bool = False
    ) -> dict[str, Any]: ...
    async def evaluate_run(
        self, run_id: str, query: str = "", result: str = "", step_traces: Any = None, complexity: str = "L3"
    ) -> list[Any]: ...
    def get_aggregate_score(self, run_id: str) -> float: ...
    def submit_l3_human_review(
        self, run_id: str, reviewer_id: str = "human", passed: bool = True,
        quality_score: float = 0.7, notes: str | None = None, dimension_scores: Any = None,
    ) -> Any: ...
    def get_run_evaluations(self, run_id: str) -> list[dict[str, Any]]: ...

    # ── 评审队列 ──
    def list_pending_reviews(self, limit: int = 50, assigned_to: str | None = None) -> list[dict[str, Any]]: ...
    def resolve_review(self, ticket_id: str, score: float, comment: str = "", reviewer: str = "") -> bool: ...
    def reject_review(self, ticket_id: str, comment: str | None = None) -> bool: ...
    def review_stats(self) -> dict[str, Any]: ...

    # ── 执行路径 ──
    def get_execution_trace(self, session_id: str) -> dict[str, Any]: ...
    def rollback(self, plan_id: str, checkpoint: str) -> bool: ...
    def snapshot(self) -> dict[str, Any]: ...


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
    "NativePlannerPort",
    "PermissionPort",
    "PlanningPort",
    "QuotaPort",
    "SemanticPort",
    "ToolRiskPort",
]