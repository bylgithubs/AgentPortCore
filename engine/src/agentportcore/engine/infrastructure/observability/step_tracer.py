from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from agentportcore.engine.domain.value_objects.step import StepRecord, StepType
from agentportcore.engine.infrastructure.postgres.database import db_manager, utc_now
from agentportcore.engine.infrastructure.postgres.models import AgentRunStep
from loguru import logger
from sqlalchemy import select


async def create_step(
    run_id: str,
    step_type: StepType | str,
    *,
    agent_id: str | None = None,
    dag_node_id: str | None = None,
    span_id: str | None = None,
    input_data: Any | None = None,
    tokens_input: int | None = None,
) -> str:
    step_id = uuid.uuid4().hex
    now = utc_now()
    step_type_str = step_type.value if isinstance(step_type, StepType) else step_type
    input_json = (
        input_data if isinstance(input_data, dict) else {"content": str(input_data)[:2000]} if input_data else None
    )

    async with db_manager.session() as db:
        result = await db.execute(
            select(AgentRunStep.step_order)
            .where(AgentRunStep.run_id == run_id)
            .order_by(AgentRunStep.step_order.desc())
            .limit(1)
        )
        row = result.scalar_one_or_none()
        next_order = (row or 0) + 1

        step = AgentRunStep(
            id=step_id,
            run_id=run_id,
            span_id=span_id,
            step_order=next_order,
            agent_id=agent_id,
            dag_node_id=dag_node_id,
            step_type=step_type_str,
            input_json=input_json,
            tokens_input=tokens_input,
            status="running",
            started_at=now,
        )
        db.add(step)
    logger.debug(f"step created: step={step_id}, type={step_type_str}, run={run_id}")
    return step_id


async def complete_step(
    step_id: str,
    *,
    status: str = "completed",
    output_data: Any | None = None,
    tokens_output: int | None = None,
    error_message: str | None = None,
) -> None:
    now = utc_now()
    output_json = (
        output_data if isinstance(output_data, dict) else {"content": str(output_data)[:4000]} if output_data else None
    )

    async with db_manager.session() as db:
        result = await db.execute(select(AgentRunStep).where(AgentRunStep.id == step_id))
        step = result.scalar_one_or_none()
        if step is None:
            logger.warning(f"step not found for completion: {step_id}")
            return

        latency = None
        if step.started_at:
            latency = int((now - step.started_at).total_seconds() * 1000)

        step.status = status
        step.output_json = output_json
        step.tokens_output = tokens_output
        step.ended_at = now
        step.latency_ms = latency
        if error_message:
            step.error_message = error_message[:2000]

        logger.debug(f"step completed: step={step_id}, status={status}, latency={latency}ms")


async def list_run_steps(run_id: str) -> list[StepRecord]:
    async with db_manager.read_session() as db:
        result = await db.execute(
            select(AgentRunStep).where(AgentRunStep.run_id == run_id).order_by(AgentRunStep.step_order.asc())
        )
        steps = result.scalars().all()
        return [
            StepRecord(
                id=s.id,
                run_id=s.run_id,
                span_id=s.span_id,
                step_order=s.step_order,
                agent_id=s.agent_id,
                dag_node_id=s.dag_node_id,
                step_type=s.step_type,
                input_json=s.input_json,
                output_json=s.output_json,
                tokens_input=s.tokens_input,
                tokens_output=s.tokens_output,
                latency_ms=s.latency_ms,
                status=s.status,
                error_message=s.error_message,
                started_at=s.started_at.isoformat() if s.started_at else None,
                ended_at=s.ended_at.isoformat() if s.ended_at else None,
            )
            for s in steps
        ]


def hash_tool_args(args: dict) -> str:
    canonical = json.dumps(args, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:24]


class StepTracer:
    """StepTracerPort 的生产实现（PostgreSQL 持久化）"""

    async def create_step(
        self,
        run_id: str,
        step_type: str,
        *,
        agent_id: str | None = None,
        input_data: dict | None = None,
    ) -> str:
        return await create_step(run_id, step_type, agent_id=agent_id, input_data=input_data)

    async def complete_step(
        self,
        step_id: str,
        *,
        status: str = "completed",
        output_data: dict | None = None,
        error_message: str | None = None,
    ) -> None:
        await complete_step(step_id, status=status, output_data=output_data, error_message=error_message)


step_tracer = StepTracer()
