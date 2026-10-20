from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class StepType(StrEnum):
    AGENT_START = "agent_start"
    LLM_CALL = "llm_call"
    TOOL_START = "tool_start"
    TOOL_END = "tool_end"
    SUBAGENT_START = "subagent_start"
    SUBAGENT_END = "subagent_end"
    DAG_NODE_START = "dag_node_start"
    DAG_NODE_END = "dag_node_end"
    APPROVAL_REQUEST = "approval_request"
    HUMAN_REVIEW = "human_review"
    RUN_COMPLETED = "run_completed"
    RUN_FAILED = "run_failed"


@dataclass
class StepRecord:
    id: str
    run_id: str
    span_id: str | None = None
    step_order: int = 0
    agent_id: str | None = None
    dag_node_id: str | None = None
    step_type: str = ""
    input_json: dict | None = None
    output_json: dict | None = None
    tokens_input: int | None = None
    tokens_output: int | None = None
    latency_ms: int | None = None
    status: str = "pending"
    error_message: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
