from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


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
