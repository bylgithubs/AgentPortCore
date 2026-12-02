from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

_MultimodalContentBlock = dict[str, Any]


class CreateRunRequest(BaseModel):
    uid: str = Field(default="default-user", description="用户ID")
    instance_id: str | None = Field(
        default=None,
        description="AgentConfigInstance ID（优先）。指定后 resolve 出 manifest_slug + 合并 config",
    )
    agent_slug: str | None = Field(
        default=None,
        description="骨架 Manifest slug（instance_id 未指定或自动路由 fallback 时使用）",
    )
    message: str | list[_MultimodalContentBlock] = Field(
        ..., description="用户消息：纯文本 str 或 多模态 content blocks 数组"
    )
    content_blocks: list[_MultimodalContentBlock] | None = Field(
        default=None, description="独立多模态内容块（可选，当 message 为 str 时追加）"
    )
    thread_id: str | None = None
    project_id: int | None = None
    agent_context: dict[str, Any] | None = Field(
        default=None,
        description="可选的额外 context override，会在实例合并后再叠加一层",
    )
    plan_type: Literal["direct", "sequential", "plan_execute", "full_orchestration"] | None = None
    plan_data: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = Field(
        default=None,
        description="前端透传的会话级元数据，如 kb_ids、preferences 等",
    )


class CreateRunResponse(BaseModel):
    run_id: str
    thread_id: str = ""
    created: bool = True
    user_message_id: int | None = None


class RunDetailResponse(BaseModel):
    id: str
    status: str
    run_type: str
    agent_slug: str
    thread_id: str | None = None
    created_by_run_id: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    execution_history: list[dict[str, Any]] = []
    token_usage: dict[str, Any] = {}
    error_type: str | None = None
    error_message: str | None = None
    planner_source: str | None = None
    planner_reasoning: str | None = None
    build_strategy: str | None = None
    baseline_plan_id: str | None = None
    baseline_similarity: float | None = None


class CancelRunResponse(BaseModel):
    cancelled: bool


class CreateThreadRequest(BaseModel):
    uid: str = Field(default="default-user")
    project_id: int | None = None
    title: str | None = None


class CreateThreadResponse(BaseModel):
    thread_id: str
    uid: str


class ListRunsByThreadResponse(BaseModel):
    runs: list[RunDetailResponse]


class ListMessagesResponse(BaseModel):
    messages: list[dict[str, Any]]


class RunResumeRequest(BaseModel):
    uid: str = Field(default="default-user")
    checkpoint_thread_id: str | None = None


class RunResumeResponse(BaseModel):
    resumed: bool
    from_checkpoint: bool = False
    checkpoint_id: str | None = None


class RouteIntentRequest(BaseModel):
    query: str
    agents: list[dict[str, Any]] | None = None


class RouteDecisionResponse(BaseModel):
    primary_agent: str
    plan: str
    complexity_level: str
    sub_agents: list[str] | None = None
    need_verify: bool = False
    complexity_confidence: float = 0.5
    complexity_source: str = "heuristic"
    instance_candidates: dict | None = None


class FederatedExecuteRequest(BaseModel):
    node_id: str
    agent_slug: str
    task: str = ""
    dag_thread_id: str | None = None
    session_context: dict[str, Any] = Field(default_factory=dict)
    execution_mode: str = "collaborative"
    parent_run_id: str | None = None
    replan_round: int = 0
    timeout_s: float = 30.0


class FederatedExecuteResponse(BaseModel):
    status: Literal["completed", "failed", "busy", "forbidden"] = "completed"
    remote_output: Any = None
    remote_status: str = "unknown"
    node_id: str
    agent_slug: str
    executed_by: str = "local_fallback"
    error: str | None = None

class ExecutionTreeNode(BaseModel):
    run_id: str
    run_type: str | None = None
    status: str | None = None
    agent_slug: str | None = None
    children: list[ExecutionTreeNode] = Field(default_factory=list)


class ExecutionTreeResponse(BaseModel):
    run_id: str
    run_type: str | None = None
    status: str | None = None
    agent_slug: str | None = None
    children: list[ExecutionTreeNode] = Field(default_factory=list)
    subagent_threads: list[str] = Field(default_factory=list)
    parent_run_id: str | None = None
    replan_round: int = 0
    dag_nodes: dict[str, Any] = Field(default_factory=dict)
    depth_limit: int = 5
    pg_fallback: str | None = None


class WaveProgressResponse(BaseModel):
    run_id: str
    total_nodes: int = 0
    completed_count: int = 0
    failed_count: int = 0
    running_count: int = 0
    pending_count: int = 0
    total_waves: int = 0
    current_wave: int = 0
    progress_pct: float = 0.0
    completed_nodes: list[str] = Field(default_factory=list)
    failed_nodes: list[str] = Field(default_factory=list)
    running_nodes: list[str] = Field(default_factory=list)
    pending_nodes: list[str] = Field(default_factory=list)
