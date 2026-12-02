from __future__ import annotations

import hashlib
import json
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from loguru import logger


def _append_query_param(url: str, key: str, value: str) -> str:
    parts = urlsplit(url)
    q = parse_qsl(parts.query, keep_blank_values=True)
    q = [(k, v) for k, v in q if k != key]
    q.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), parts.fragment))


async def _load_run(run_id: str):
    from agentportcore.engine.application.deps import run_repository

    return await run_repository.get(run_id)


async def load_messages(thread_id: str) -> list[dict]:
    from agentportcore.engine.application.deps import message_repository

    return await message_repository.list_by_thread(thread_id)


async def persist_assistant_message(
    thread_id: str,
    uid: str,
    content: str,
    extra_metadata: dict | None = None,
) -> None:
    import asyncio

    from agentportcore.engine.application.deps import message_repository

    await message_repository.create(
        thread_id=thread_id,
        role="assistant",
        content=content,
        extra_metadata=extra_metadata or {},
    )

    try:
        from agentportcore.engine.agents.memory.session_memory import SessionMemoryService

        messages = [{"role": "assistant", "content": content}]
        asyncio.create_task(
            SessionMemoryService(uid).update_summary_tree(thread_id, messages)
        )
    except Exception as exc:
        from agentportcore.engine.application.deps import logger

        logger.debug(f"summary tree update failed for thread {thread_id}: {exc}")


async def _compute_manifest(agent_slug: str, context: dict) -> tuple[dict, str]:
    manifest = {
        "agent_slug": agent_slug,
        "context_keys": sorted(context.keys()),
        "tools_count": len(context.get("tools") or []),
        "system_prompt_hash": hashlib.sha256(context.get("system_prompt", "").encode()).hexdigest()[:16],
    }
    fingerprint_data = json.dumps(manifest, sort_keys=True, default=str)
    fingerprint = hashlib.sha256(fingerprint_data.encode()).hexdigest()
    return manifest, fingerprint


async def _persist_manifest(run_id: str, manifest: dict, fingerprint: str) -> None:
    from agentportcore.engine.application.deps import run_repository

    await run_repository.update_manifest(run_id, manifest, fingerprint)


async def get_checkpointer():
    from agentportcore.engine.application import deps
    from agentportcore.engine.config.settings import get_settings

    settings = get_settings()
    if not settings.checkpoint_enabled:
        return None

    backend = deps.checkpoint_store

    saver = None

    if settings.checkpoint_store == "postgres":
        saver = backend

    if saver is None:
        try:
            from langgraph.checkpoint.memory import InMemorySaver

            saver = InMemorySaver()
        except Exception:
            return None

    if settings.checkpoint_mode == "delta":
        try:
            from agentportcore.engine.infrastructure.checkpoint.delta_saver import DeltaCheckpointDecorator

            saver = DeltaCheckpointDecorator(saver)
        except Exception as exc:
            logger.warning(f"DeltaCheckpointDecorator init failed, using plain saver: {exc}")

    return saver


async def get_store():
    from agentportcore.engine.config.settings import get_settings

    settings = get_settings()
    if not settings.store_enabled:
        return None
    try:
        from langgraph.store.memory import InMemoryStore

        return InMemoryStore()
    except Exception:
        return None
