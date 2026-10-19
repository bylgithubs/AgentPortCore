from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class EvaluateRunRequest(BaseModel):
    run_id: str
    suite_id: str
    run_output: dict[str, Any]
    llm_judge: bool = True


class EvaluationResultSchema(BaseModel):
    criterion_id: str
    level: str
    score: float
    status: str
    message: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class EvaluateRunResponse(BaseModel):
    run_id: str
    suite_id: str
    results: list[EvaluationResultSchema] = Field(default_factory=list)
    aggregate_score: float = 0.0
    overall_pass: bool = False
    pending_l3_count: int = 0


class HumanReviewTicketSubmitRequest(BaseModel):
    run_id: str
    suite_id: str
    criterion_id: str
    description: str
    run_output: dict[str, Any]


class HumanReviewResolveRequest(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    comment: str | None = None
    reviewer: str | None = None


class HumanReviewRejectRequest(BaseModel):
    comment: str | None = None
