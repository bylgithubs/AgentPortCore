from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class StepInfo:
    id: str
    run_id: str
    step_order: int
    step_type: str
    tool_name: str | None = None
    input_json: dict[str, Any] | None = None
    output_json: dict[str, Any] | None = None
    tokens_input: int | None = None
    tokens_output: int | None = None
    latency_ms: int | None = None
    status: str = "pending"
    error_message: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
