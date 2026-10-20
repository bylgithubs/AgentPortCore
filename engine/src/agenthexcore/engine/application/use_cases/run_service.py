from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass

from agenthexcore.engine.application.deps import (
    conversation_repository,
    message_repository,
    run_repository,
    scheduler,
    security_gateway,
)
from agenthexcore.engine.infrastructure.observability.otel_tracer import tracer


@dataclass
class CreateRunResult:
    run_id: str
    thread_id: str = ""
    created: bool = True


def subagent_child_thread_id(parent_thread_id: str, agent_slug: str, tool_call_id: str) -> str:
    raw = f"{parent_thread_id}:{agent_slug}:{tool_call_id}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


async def create_conversation(uid: str, project_id: int | None = None, title: str | None = None) -> str:
    if project_id is None:
        proj_result = await security_gateway.verify_project_access(uid=uid, project_id=None)
        if proj_result.details and proj_result.details.get("project_id"):
            project_id = proj_result.details["project_id"]

    thread_id = uuid.uuid4().hex[:16]
    await conversation_repository.create(thread_id=thread_id, uid=uid, project_id=project_id or 1, title=title)
    return thread_id


async def create_chat_run(
    *,
    uid: str,
    agent_slug: str,
    message: str,
    thread_id: str | None = None,
    project_id: int | None = None,
    agent_context: dict | None = None,
    plan_type: str | None = None,
    plan_data: dict | None = None,
) -> CreateRunResult:
    span = tracer.start_span(
        "create_chat_run",
        attributes={
            "agent_slug": agent_slug,
            "uid": uid,
            "thread_id": thread_id or "(new)",
            "plan_type": plan_type or "default",
        },
    )
    try:
        if thread_id is None:
            auto_title = message.strip().replace("\n", " ")[:64] if message else None
            thread_id = await create_conversation(uid, project_id=project_id, title=auto_title)
        else:
            existing = await conversation_repository.get(thread_id)
            if existing is None:
                await conversation_repository.create(
                    thread_id=thread_id,
                    uid=uid,
                    project_id=project_id or 1,
                )

        gate = await security_gateway.verify_four_layer_gate(
            uid=uid, project_id=project_id, thread_id=thread_id, run_id=None
        )
        if not gate.passed:
            span.record_exception(PermissionError(f"Security gate failed at level {gate.level}"))
            raise PermissionError(f"Security gate failed at level {gate.level}: {gate.details}")

        await message_repository.create(thread_id=thread_id, role="user", content=message)

        run_id = uuid.uuid4().hex
        run_dict = {
            "id": run_id,
            "conversation_thread_id": thread_id,
            "uid": uid,
            "agent_slug": agent_slug,
            "project_id": project_id,
            "run_type": "chat",
            "runtime_scope_id": thread_id,
            "status": "queued",
            "input_payload": {"message": message, "agent_context": agent_context or {}},
            "plan_type": plan_type,
            "plan_data": plan_data,
        }
        await run_repository.save(run_dict)

        await scheduler.submit_run(run_id)
        span.set_attribute("run_id", run_id)
        span.set_attribute("result", "queued")
        return CreateRunResult(run_id=run_id, thread_id=thread_id)
    except Exception as exc:
        span.record_exception(exc)
        raise
    finally:
        span.end()
        tracer.end_span(span)


async def create_subagent_run(
    *,
    uid: str,
    agent_slug: str,
    parent_run_id: str,
    parent_thread_id: str,
    description: str,
    tool_call_id: str,
    project_id: int | None = None,
) -> CreateRunResult:

    span = tracer.start_span(
        "create_subagent_run",
        attributes={
            "agent_slug": agent_slug,
            "parent_run_id": parent_run_id,
            "parent_thread_id": parent_thread_id,
            "tool_call_id": tool_call_id,
        },
    )
    try:
        thread_id = subagent_child_thread_id(parent_thread_id, agent_slug, tool_call_id)

        existing_run = await run_repository.get(thread_id)
        if existing_run:
            span.set_attribute("run_id", str(existing_run.id))
            span.set_attribute("result", "reused")
            return CreateRunResult(run_id=str(existing_run.id), created=False)

        run_id = uuid.uuid4().hex
        run_dict = {
            "id": run_id,
            "conversation_thread_id": thread_id,
            "uid": uid,
            "agent_slug": agent_slug,
            "project_id": project_id,
            "run_type": "subagent",
            "runtime_scope_id": parent_thread_id,
            "created_by_run_id": parent_run_id,
            "parent_thread_id": parent_thread_id,
            "status": "queued",
            "input_payload": {"message": description, "agent_context": {}},
        }
        await run_repository.save(run_dict)

        await scheduler.submit_run(run_id)
        span.set_attribute("run_id", run_id)
        span.set_attribute("result", "queued")
        return CreateRunResult(run_id=run_id)
    except Exception as exc:
        span.record_exception(exc)
        raise
    finally:
        span.end()
        tracer.end_span(span)


async def get_run(run_id: str) -> dict | None:
    return await run_repository.get(run_id)


async def cancel_run(run_id: str) -> bool:
    return await run_repository.cancel_run(run_id)


async def list_runs_by_thread(thread_id: str) -> list[dict]:
    return await run_repository.list_by_thread(thread_id)


async def list_messages(thread_id: str) -> list[dict]:
    return await message_repository.list_by_thread(thread_id)
