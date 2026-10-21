"""Dynamic Core 完整版 Port 组协议 — Core 内部实现接口。

与 contracts.hexagon_ports 的分工（非重复定义，是合理分层）：
┌─────────────────────────────────────────────────────────────────┐
│ contracts/hexagon_ports.py   ← Layer2 Application → Layer3 Domain │
│                                最小跨层契约（精简、稳定）         │
│                                供 Application 层 + Adapter 层调用 │
├─────────────────────────────────────────────────────────────────┤
│ dynamic/ports/port_groups.py ← Core 内部 Dynamic Core 完整接口    │
│                                细粒度方法（PlanState 枚举、       │
│                                insert_step / rollback 等）       │
│                                供 Core 内部 Dynamic Port Bundle   │
│                                实现类使用                         │
└─────────────────────────────────────────────────────────────────┘

两者方法签名一致（是同一个 Protocol 的两种声明粒度），
Application 层只 import contracts.hexagon_ports，Core 内部实现选任一均可。
"""

from __future__ import annotations

from typing import Any, Literal, Protocol, runtime_checkable

PlanState = Literal["pending", "executing", "paused", "completed", "failed", "interrupted"]


@runtime_checkable
class PlanningPort(Protocol):
    """动态规划Port组 — 基于LangGraph的状态图执行、自动重规划。

    对齐方案2细粒度Port覆盖：
    - PlanGeneratorPort.build_graph
    - PlanModifierPort.insert_step / delete_step / reorder_steps / replace_step
    - PlanStatePort.get_plan_state / set_plan_state
    """

    async def build_graph(self, intent: str, available_agents: list[dict[str, Any]]) -> Any: ...
    async def execute_plan(self, plan: Any, context: dict[str, Any]) -> dict[str, Any]: ...
    async def replan(self, session_id: str, failed_node_id: str, reason: str) -> Any: ...

    def get_plan_state(self, plan_id: str) -> PlanState: ...
    def set_plan_state(self, plan_id: str, state: PlanState) -> None: ...

    def insert_step(self, plan_id: str, step: dict[str, Any], after_step_id: str | None = None) -> str: ...
    def delete_step(self, plan_id: str, step_id: str) -> bool: ...
    def reorder_steps(self, plan_id: str, new_order: list[str]) -> None: ...
    def replace_step(self, plan_id: str, step_id: str, new_step: dict[str, Any]) -> bool: ...

    def cleanup(self, plan_id: str, thread_id: str | None = None) -> None:
        """清理 PlanEntity + LangGraph checkpoint 数据（可选：同时清 thread）。

        checkpointer.delete_thread 会删除 LangGraph checkpoint 表中对应 thread 的全部分支。
        plans/plan_steps 表用 CASCADE 外键，PlanEntity 删除自动级联删除 step 数据。
        """

    def list_plans(
        self,
        status: str | None = None,
        complexity: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]: ...

    def get_plan_detail(self, plan_id: str) -> dict[str, Any] | None: ...


@runtime_checkable
class CollaborationPort(Protocol):
    """多Agent协作Port组 — 加权共识、DAG Wave并行、联邦路由、核心级共享上下文。

    对齐方案2细粒度Port覆盖：
    - TaskDecomposerPort.wave_execute
    - AgentNegotiatorPort.weighted_consensus
    - SharedContextPort.get_shared_context / write_shared_context
    """

    async def route_federation(self, task: str, engine_type: str | None = None) -> Any: ...
    async def wave_execute(self, dag_plan: Any, context: dict[str, Any]) -> list[Any]: ...
    async def weighted_consensus(self, proposals: list[dict[str, Any]], weights: dict[str, float]) -> float: ...
    async def execute_via_deepagents(self, user_input: str, subtasks: list[dict[str, Any]], agents: list[dict[str, Any]], max_depth: int = 5, timeout_s: float = 120.0) -> Any: ...

    def get_shared_context(self, run_id: str, key: str | None = None, default: Any = None) -> Any: ...
    def write_shared_context(
        self, run_id: str, key: str, value: Any, writer: str, expected_version: int | None = None
    ) -> bool: ...

    def start_bounded_collaboration(
        self,
        collaborators: list[dict[str, Any]],
        *,
        max_collaborators: int = 3,
        max_debate_rounds: int = 5,
        consensus_threshold: float = 0.6,
        min_collaborators_for_consensus: int = 2,
    ) -> dict[str, Any]: ...
    def get_bounded_collaboration(self, collaboration_id: str) -> dict[str, Any]: ...
    def transition_bounded_collaboration(self, collaboration_id: str, target_state: str) -> dict[str, Any]: ...
    def delete_bounded_collaboration(self, collaboration_id: str) -> bool: ...


@runtime_checkable
class SemanticPort(Protocol):
    """模糊映射Port组 — 意图路由、复杂任务拆解、Agent能力匹配。

    对齐方案2细粒度Port覆盖：
    - IntentExtractorPort.classify_intent
    - ConstraintParserPort（通过 decompose 中隐含的约束解析实现）
    - PlanSynthesizerPort.decompose
    """

    async def classify_intent(self, user_input: str) -> str: ...
    async def decompose(self, user_input: str) -> list[dict[str, Any]]: ...
    async def match_agents(self, subtask: dict[str, Any], agents: list[dict[str, Any]]) -> list[dict[str, Any]]: ...


@runtime_checkable
class InterventionPort(Protocol):
    """干预接入Port组 — 人工审批、用户澄清、三层评审、执行路径暴露、回滚。

    对齐方案2细粒度Port覆盖：
    - ExecutionTracerPort.get_execution_trace
    - InterventionPort.request_human / request_clarification / evaluate
    - RollbackPort.rollback
    """

    async def request_human(self, node_id: str, reason: str) -> dict[str, Any]: ...
    async def request_clarification(self, question: str, context: dict[str, Any]) -> str: ...
    async def evaluate(self, output: Any, level: str = "l1") -> dict[str, Any]: ...

    def get_execution_trace(self, session_id: str) -> dict[str, Any]: ...
    def rollback(self, plan_id: str, checkpoint: str) -> bool: ...

    async def evaluate_l1_rules(
        self, suite_id: str, run_output: Any, run_id: str = "", llm_judge: bool = False
    ) -> dict[str, Any]: ...
    def list_pending_reviews(self, limit: int = 50, assigned_to: str | None = None) -> list[dict[str, Any]]: ...
    def resolve_review(self, ticket_id: str, score: float, comment: str = "", reviewer: str = "") -> bool: ...
    def reject_review(self, ticket_id: str, comment: str | None = None) -> bool: ...
    def review_stats(self) -> dict[str, Any]: ...
    async def evaluate_run(
        self, run_id: str, query: str = "", result: str = "", step_traces: Any = None, complexity: str = "L3"
    ) -> list[Any]: ...
    def get_aggregate_score(self, run_id: str) -> float: ...
    def submit_l3_human_review(
        self, run_id: str, reviewer_id: str = "human", passed: bool = True,
        quality_score: float = 0.7, notes: str | None = None, dimension_scores: Any = None,
    ) -> Any: ...
    def get_run_evaluations(self, run_id: str) -> list[dict[str, Any]]: ...
    def snapshot(self) -> dict[str, Any]: ...