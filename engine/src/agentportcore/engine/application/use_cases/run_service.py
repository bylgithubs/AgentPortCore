from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any

from agentportcore.engine.application.deps import (
    conversation_repository,
    message_repository,
    run_repository,
    scheduler,
    security_gateway,
)
from agentportcore.engine.infrastructure.observability.otel_tracer import tracer


@dataclass
class CreateRunResult:
    run_id: str
    thread_id: str = ""
    created: bool = True
    user_message_id: int | None = None


def subagent_child_thread_id(parent_thread_id: str, agent_slug: str, tool_call_id: str) -> str:
    raw = f"{parent_thread_id}:{agent_slug}:{tool_call_id}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


async def _resolve_default_project_id(uid: str) -> int:
    proj_result = await security_gateway.verify_project_access(uid=uid, project_id=None)
    if proj_result.details and proj_result.details.get("project_id"):
        return int(proj_result.details["project_id"])
    return 1


async def create_conversation(uid: str, project_id: int | None = None, title: str | None = None) -> str:
    if project_id is None:
        project_id = await _resolve_default_project_id(uid)

    thread_id = uuid.uuid4().hex[:16]
    await conversation_repository.create(thread_id=thread_id, uid=uid, project_id=project_id or 1, title=title)
    return thread_id


def extract_text_from_multimodal(message: str | list[dict]) -> str:
    if isinstance(message, str):
        return message
    if isinstance(message, list):
        parts: list[str] = []
        for item in message:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get("type") in ("text", None):
                    parts.append(item.get("text") or item.get("content") or "")
        return "\n".join(p for p in parts if p)
    return str(message)


def extract_content_blocks(message: str | list[dict], extra_blocks: list[dict] | None = None) -> list[dict] | None:
    from agentportcore.engine.domain.entities.message import validate_content_blocks

    blocks: list[dict] = []
    if isinstance(message, list):
        for item in message:
            if isinstance(item, dict):
                item_type = item.get("type", "text")
                if item_type not in ("text",):
                    normalized = {"type": item_type}
                    for k in ("url", "content", "data", "mime_type", "metadata"):
                        if item.get(k) is not None:
                            normalized[k] = item[k]
                    blocks.append(normalized)
    if extra_blocks:
        for b in extra_blocks:
            if isinstance(b, dict):
                blocks.append(b)
    if not blocks:
        return None
    return validate_content_blocks(blocks) or None


def summarize_multimodal_blocks(blocks: list[dict] | None) -> dict:
    if not blocks:
        return {}
    from collections import Counter

    counts: Counter[str] = Counter()
    for b in blocks:
        t = (b.get("type") or "text").lower()
        counts[t] += 1
    media_count = sum(v for k, v in counts.items() if k in ("image", "image_url", "audio", "video", "document", "pdf", "file"))
    data_urls = sum(1 for b in blocks if isinstance(b.get("url"), str) and b["url"].startswith("data:"))
    return {
        "total_blocks": len(blocks),
        "media_blocks": media_count,
        "by_type": dict(counts),
        "has_data_urls": data_urls > 0,
        "mime_types": sorted({b.get("mime_type", "") for b in blocks if b.get("mime_type")})[:10],
    }


async def _resolve_instance_context(
    instance_id: str | None,
    agent_slug: str | None,
    extra_context: dict | None = None,
) -> tuple[str, str | None, dict]:
    from agentportcore.engine.application.deps import get_agent_config_service

    """Resolve instance → (manifest_slug, instance_id, merged_context).

    Resolution order:
    1. instance_id 存在且能查到实例 → 用实例的 manifest_slug + 合并 config
    2. agent_slug 存在 → 直接用骨架 slug + 骨架 default_config
    3. 都没有 → ChatbotAgent + 空 context（由 router 层决定何时走这里）
    """
    if instance_id is not None:
        svc = get_agent_config_service()
        instance = await svc.get_instance(instance_id)
        if instance is not None:
            manifest_slug = instance.manifest_slug
            ctx = await svc.resolve_context(instance_id)
            merged = ctx.to_dict() if ctx else {}
            if extra_context:
                merged.update(extra_context)
            return manifest_slug, instance_id, merged

    fallback_slug = agent_slug or "ChatbotAgent"
    merged = dict(extra_context) if extra_context else {}
    return fallback_slug, instance_id, merged


async def create_chat_run(
    *,
    uid: str,
    agent_slug: str | None = None,
    message: str | list[dict],
    content_blocks: list[dict] | None = None,
    thread_id: str | None = None,
    project_id: int | None = None,
    agent_context: dict | None = None,
    plan_type: str | None = None,
    plan_data: dict | None = None,
    instance_id: str | None = None,
) -> CreateRunResult:
    resolved_slug, resolved_instance_id, resolved_context = await _resolve_instance_context(
        instance_id, agent_slug, agent_context
    )

    span = tracer.start_span(
        "create_chat_run",
        attributes={
            "agent_slug": resolved_slug,
            "instance_id": resolved_instance_id or "(none)",
            "uid": uid,
            "thread_id": thread_id or "(new)",
            "plan_type": plan_type or "default",
        },
    )
    try:
        text_message = extract_text_from_multimodal(message)
        merged_blocks = extract_content_blocks(message, content_blocks)

        if thread_id is None:
            auto_title = text_message.strip().replace("\n", " ")[:64] if text_message else None
            thread_id = await create_conversation(uid, project_id=project_id, title=auto_title)
        else:
            existing = await conversation_repository.get(thread_id)
            if existing is None:
                if project_id is None:
                    project_id = await _resolve_default_project_id(uid)
                await conversation_repository.create(
                    thread_id=thread_id,
                    uid=uid,
                    project_id=project_id or 1,
                )
            elif existing.get("uid") != uid:
                import uuid as _uuid
                thread_id = f"thread-{uid}-{_uuid.uuid4().hex[:12]}"
                auto_title = text_message.strip().replace("\n", " ")[:64] if text_message else None
                if project_id is None:
                    project_id = await _resolve_default_project_id(uid)
                await conversation_repository.create(
                    thread_id=thread_id,
                    uid=uid,
                    project_id=project_id or 1,
                    title=auto_title,
                )

        gate = await security_gateway.verify_four_layer_gate(
            uid=uid, project_id=project_id, thread_id=thread_id, run_id=None
        )
        if not gate.passed:
            span.record_exception(PermissionError(f"Security gate failed at level {gate.level}"))
            raise PermissionError(f"Security gate failed at level {gate.level}: {gate.details}")

        user_msg = await message_repository.create(
            thread_id=thread_id,
            role="user",
            content=text_message,
            content_blocks=merged_blocks,
        )

        run_id = uuid.uuid4().hex
        input_payload: dict[str, Any] = {"message": text_message, "agent_context": resolved_context or {}}
        if merged_blocks:
            input_payload["content_blocks"] = merged_blocks
            summary = summarize_multimodal_blocks(merged_blocks)
            if summary:
                input_payload["multimodal_summary"] = summary
        run_dict = {
            "id": run_id,
            "conversation_thread_id": thread_id,
            "uid": uid,
            "agent_slug": resolved_slug,
            "instance_id": resolved_instance_id,
            "project_id": project_id,
            "run_type": "chat",
            "runtime_scope_id": thread_id,
            "status": "queued",
            "input_payload": input_payload,
            "plan_type": plan_type,
            "plan_data": plan_data,
        }
        await run_repository.save(run_dict)

        await scheduler.submit_run(run_id)
        span.set_attribute("run_id", run_id)
        span.set_attribute("result", "queued")
        return CreateRunResult(run_id=run_id, thread_id=thread_id, user_message_id=user_msg.get("id"))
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
    instance_id: str | None = None,
    agent_context: dict | None = None,
) -> CreateRunResult:

    span = tracer.start_span(
        "create_subagent_run",
        attributes={
            "agent_slug": agent_slug,
            "instance_id": instance_id or "(none)",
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

        resolved_slug = agent_slug
        resolved_instance_id = instance_id
        resolved_context: dict = dict(agent_context) if agent_context else {}

        if instance_id is not None and not agent_context:
            resolved_slug, resolved_instance_id, resolved_context = await _resolve_instance_context(
                instance_id, agent_slug, agent_context
            )

        run_id = uuid.uuid4().hex
        run_dict = {
            "id": run_id,
            "conversation_thread_id": thread_id,
            "uid": uid,
            "agent_slug": resolved_slug,
            "instance_id": resolved_instance_id,
            "project_id": project_id,
            "run_type": "subagent",
            "runtime_scope_id": parent_thread_id,
            "created_by_run_id": parent_run_id,
            "parent_thread_id": parent_thread_id,
            "status": "queued",
            "input_payload": {"message": description, "agent_context": resolved_context},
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
    run = await run_repository.get(run_id)
    if run is None:
        return None
    return _run_to_dict(run)


def _run_to_dict(run: Any) -> dict[str, Any]:
    from agentportcore.engine.domain.entities.run import Run as RunEntity

    if isinstance(run, dict):
        return run
    if not isinstance(run, RunEntity):
        return {"id": str(getattr(run, "id", "")), "status": getattr(run, "status", "")}

    def _norm(v: Any) -> Any:
        if hasattr(v, "value"):
            return v.value
        if hasattr(v, "isoformat"):
            return v.isoformat()
        if hasattr(v, "hex"):
            return v.hex
        return v

    from dataclasses import fields as _dc_fields

    result: dict[str, Any] = {}
    for f in _dc_fields(run):
        result[f.name] = _norm(getattr(run, f.name))
    result["attempt_count"] = run.attempt_count
    result["last_attempt_no"] = run.last_attempt_no
    result["duration_ms"] = run.duration_ms
    return result


async def cancel_run(run_id: str) -> bool:
    return await run_repository.cancel_run(run_id)


async def list_runs_by_thread(thread_id: str) -> list[dict]:
    return await run_repository.list_by_thread(thread_id)


async def list_messages(thread_id: str) -> list[dict]:
    return await message_repository.list_by_thread(thread_id)


async def delete_message(message_id: int) -> bool:
    return await message_repository.delete(message_id)


async def rollback_thread(thread_id: str, message_id: int) -> int:
    return await message_repository.delete_from(thread_id, message_id)
