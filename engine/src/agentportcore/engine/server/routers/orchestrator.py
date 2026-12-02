from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

router = APIRouter(tags=["orchestrator"])


class ComplexityAssessmentRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)


class ComplexityAssessmentResponse(BaseModel):
    level: Literal["L1", "L2", "L3", "L4"]
    subtask_count: int
    needs_parallel: bool
    needs_reflection: bool
    needs_deep_search: bool
    target_agents: list[str]
    reasoning: str


@router.post("/orchestrator/assess", response_model=ComplexityAssessmentResponse)
async def orchestrator_assess(req: ComplexityAssessmentRequest) -> ComplexityAssessmentResponse:
    from agentportcore.engine.orchestrator.complexity_evaluator import ComplexityEvaluator
    evaluator = ComplexityEvaluator()
    assessment = await evaluator.evaluate(req.query)
    return ComplexityAssessmentResponse(**assessment.model_dump())
