from __future__ import annotations

from typing import Any, Literal

from agentportcore.engine.domain.dynamic.ports.port_groups import PlanState
from agentportcore.engine.domain.entities.plan import PlanStatus, StepStatus
from pydantic import BaseModel, Field


class FlowNodeSchema(BaseModel):
    node_id: str
    node_type: Literal[
        "start", "end", "agent", "code", "condition", "parallel", "loop",
        "plan", "security_gate", "approval", "execute", "sla", "closure", "subflow",
    ]
    label: str = ""
    agent_slug: str | None = None
    code_handler: str | None = None
    condition_expr: str | None = None
    parallel_node_ids: list[str] = Field(default_factory=list)
    max_iterations: int | None = None
    scope: Literal["outer", "kernel"] = "kernel"
    is_guardian: bool = False
    subflow_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class FlowEdgeSchema(BaseModel):
    from_node: str
    to_node: str
    condition: str | None = None
    fallback: str | None = None


class FlowCreateRequest(BaseModel):
    flow_id: str
    name: str
    description: str = ""
    start_node_id: str = "start"
    end_node_id: str = "end"
    version: str = "1.0.0"
    metadata: dict[str, Any] = Field(default_factory=dict)
    nodes: list[FlowNodeSchema]
    edges: list[FlowEdgeSchema]


class FlowCreateResponse(BaseModel):
    flow_id: str
    version: str
    created: bool = True
    validation_errors: list[str] = Field(default_factory=list)


class FlowDetailResponse(BaseModel):
    flow_id: str
    name: str
    description: str
    version: str
    node_count: int
    edge_count: int
    nodes: list[FlowNodeSchema]
    edges: list[FlowEdgeSchema]
    metadata: dict[str, Any] = Field(default_factory=dict)


class FlowListResponse(BaseModel):
    flows: list[dict[str, Any]]


class FlowRunRequest(BaseModel):
    flow_id: str | None = None
    version: str | None = None
    initial_input: dict[str, Any] = Field(default_factory=dict)


class FlowRunResponse(BaseModel):
    flow_id: str
    run_id: str | None = None
    success: bool
    failed: bool = False
    error_message: str | None = None
    step_count: int = 0
    completed_nodes: list[str] = Field(default_factory=list)
    final_output: dict[str, Any] = Field(default_factory=dict)
    node_results: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PlanStateResponse(BaseModel):
    plan_id: str
    state: PlanState


class PlanModifierRequest(BaseModel):
    step_id: str | None = None
    step: dict[str, Any] = Field(default_factory=dict)
    after_step_id: str | None = None


class PlanOrderRequest(BaseModel):
    new_order: list[str]


class PlanModifierResponse(BaseModel):
    success: bool
    step_id: str | None = None
    message: str | None = None


class SharedContextReadRequest(BaseModel):
    run_id: str
    key: str | None = None


class SharedContextWriteRequest(BaseModel):
    key: str
    value: Any
    writer: str
    expected_version: int | None = None


class SharedContextResponse(BaseModel):
    run_id: str
    key: str | None = None
    value: Any = None
    all_entries: dict[str, Any] = Field(default_factory=dict)


class ExecutionTraceResponse(BaseModel):
    session_id: str
    trace: dict[str, Any] = Field(default_factory=dict)


class RollbackRequest(BaseModel):
    plan_id: str
    checkpoint: str


class RollbackResponse(BaseModel):
    success: bool
    plan_id: str
    checkpoint: str | None = None


class PlanListItem(BaseModel):
    plan_id: str
    tenant_id: str = "default"
    status: PlanStatus
    plan_type: str | None = None
    complexity_level: str | None = None
    verify_step_id: str | None = None
    n_steps: int = 0
    created_at: str | None = None
    updated_at: str | None = None


class PlanStepDetail(BaseModel):
    step_id: str
    agent: str | None = None
    description: str | None = None
    action: str | None = None
    status: StepStatus
    depends_on: list[str] = Field(default_factory=list)
    wave: int = 0
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    latency_ms: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class PlanListResponse(BaseModel):
    plans: list[PlanListItem]
    total: int
    limit: int = 50
    offset: int = 0


class PlanDetailResponse(BaseModel):
    plan_id: str
    tenant_id: str = "default"
    status: PlanStatus
    plan_type: str | None = None
    complexity_level: str | None = None
    verify_step_id: str | None = None
    waves: list[Any] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    steps: list[PlanStepDetail] = Field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None


def _rebuild_all_schemas():
    FlowNodeSchema.model_rebuild()
    FlowEdgeSchema.model_rebuild()
    FlowCreateRequest.model_rebuild()
    FlowCreateResponse.model_rebuild()
    FlowDetailResponse.model_rebuild()
    FlowListResponse.model_rebuild()
    FlowRunRequest.model_rebuild()
    FlowRunResponse.model_rebuild()
    PlanStateResponse.model_rebuild()
    PlanModifierRequest.model_rebuild()
    PlanOrderRequest.model_rebuild()
    PlanModifierResponse.model_rebuild()
    SharedContextReadRequest.model_rebuild()
    SharedContextWriteRequest.model_rebuild()
    SharedContextResponse.model_rebuild()
    ExecutionTraceResponse.model_rebuild()
    RollbackRequest.model_rebuild()
    RollbackResponse.model_rebuild()
    PlanListItem.model_rebuild()
    PlanStepDetail.model_rebuild()
    PlanListResponse.model_rebuild()
    PlanDetailResponse.model_rebuild()


_rebuild_all_schemas()
