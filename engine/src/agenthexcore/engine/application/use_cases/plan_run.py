from __future__ import annotations

import contextlib
from dataclasses import dataclass
from typing import Any


def _get_complexity_estimator():
    from agenthexcore.engine.domain.dynamic.services.complexity_estimator import ComplexityEstimator

    return ComplexityEstimator()


def _get_dag_plan_builder():
    from agenthexcore.engine.domain.dynamic.services.dag_plan_builder import DagPlanBuilder

    return DagPlanBuilder()


def _make_build_plan_input(
    query: str, primary_agent: str, plan_type: str, complexity_level, sub_agents: list[str], need_verify: bool
):
    from agenthexcore.engine.domain.dynamic.services.dag_plan_builder import BuildPlanInput

    return BuildPlanInput(
        query=query,
        primary_agent=primary_agent,
        plan_type=plan_type,
        complexity_level=complexity_level,
        sub_agents=sub_agents,
        need_verify=need_verify,
    )


from agenthexcore.engine.domain.value_objects.agent_capability import ComplexityLevel
from agenthexcore.engine.domain.value_objects.run_status import RunType


@dataclass
class PlanResult:
    plan: Any
    complexity_assessment: Any
    run_type: RunType
    estimated_waves: int


class PlanRunUseCase:
    """Run 规划用例：根据用户 query 自动选择 run 类型和 DAG 计划

    注意：本类直接使用 domain 内部 Service (ComplexityEstimator, DagPlanBuilder)，
    属于渐进迁移中的老旧模块，目标是改用 domain.dynamic.ports.PlanningPort 调用。
    """

    def __init__(
        self,
        estimator=None,
        plan_builder=None,
    ) -> None:
        self._estimator = estimator or _get_complexity_estimator()
        self._plan_builder = plan_builder or _get_dag_plan_builder()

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
            _make_build_plan_input(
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
