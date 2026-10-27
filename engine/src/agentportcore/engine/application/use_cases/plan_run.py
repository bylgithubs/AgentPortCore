from __future__ import annotations

import contextlib
from dataclasses import dataclass
from typing import Any

from agentportcore.engine.application import deps
from agentportcore.engine.domain.value_objects.agent_capability import ComplexityLevel
from agentportcore.engine.domain.value_objects.run_status import RunType


@dataclass
class PlanResult:
    plan: Any
    complexity_assessment: Any
    run_type: RunType
    estimated_waves: int


class PlanRunUseCase:
    def __init__(
        self,
        estimator=None,
        plan_builder=None,
    ) -> None:
        self._estimator = estimator or deps.get_complexity_estimator()
        self._plan_builder = plan_builder or deps.get_dag_plan_builder()

    async def execute(
        self,
        query: str,
        *,
        primary_agent: str = "chatbot",
        force_plan_type: str | None = None,
        force_complexity: str | None = None,
        sub_agents: list[str] | None = None,
    ) -> PlanResult:
        assessment = self._estimator.assess(query)

        if force_complexity:
            with contextlib.suppress(ValueError):
                assessment.level = ComplexityLevel(force_complexity)

        if force_plan_type:
            plan_type = force_plan_type
        elif assessment.level == ComplexityLevel.L1_SIMPLE:
            plan_type = "chat"
        elif assessment.level in (ComplexityLevel.L3_COMPLEX, ComplexityLevel.L4_ADVANCED):
            plan_type = "plan_execute"
        else:
            plan_type = "dag"

        run_type = RunType(plan_type) if plan_type != "dag" else RunType.DAG

        plan = self._plan_builder.build(
            deps.make_build_plan_input(
                query=query,
                primary_agent=primary_agent,
                plan_type=plan_type if plan_type != "chat" else "dag",
                complexity_level=assessment.level,
                sub_agents=sub_agents or [],
                need_verify=assessment.level.need_verification,
            )
        )

        return PlanResult(
            plan=plan,
            complexity_assessment=assessment,
            run_type=run_type,
            estimated_waves=len(plan.waves),
        )
