from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class FlowNodeSchema(BaseModel):
    node_id: str
    node_type: Literal["start", "end", "agent", "code", "condition", "parallel", "loop"]
    label: str = ""
    agent_slug: str | None = None
    code_handler: str | None = None
    condition_expr: str | None = None
    parallel_node_ids: list[str] = Field(default_factory=list)
    max_iterations: int | None = None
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
    success: bool
    failed: bool = False
    error_message: str | None = None
    step_count: int = 0
    completed_nodes: list[str] = Field(default_factory=list)
    final_output: dict[str, Any] = Field(default_factory=dict)
