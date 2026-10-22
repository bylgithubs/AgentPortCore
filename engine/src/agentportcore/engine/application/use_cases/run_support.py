from __future__ import annotations

import contextlib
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


async def persist_assistant_message(thread_id: str, uid: str, content: str) -> None:
    from agentportcore.engine.application.deps import message_repository

    await message_repository.create(thread_id=thread_id, role="assistant", content=content)


async def _compute_manifest(agent_slug: str, context: dict) -> tuple[dict, str]:
    manifest = {
        "agent_slug": agent_slug,
        "context_keys": sorted(context.keys()),
        "tools_count": len(context.get("tools", [])),
        "system_prompt_hash": hashlib.sha256(context.get("system_prompt", "").encode()).hexdigest()[:16],
    }
    fingerprint_data = json.dumps(manifest, sort_keys=True, default=str)
    fingerprint = hashlib.sha256(fingerprint_data.encode()).hexdigest()
    return manifest, fingerprint


async def _persist_manifest(run_id: str, manifest: dict, fingerprint: str) -> None:
    from agentportcore.engine.application.deps import run_repository

    await run_repository.update_manifest(run_id, manifest, fingerprint)


async def get_checkpointer():
    from agentportcore.engine.config.settings import get_settings

    settings = get_settings()
    if not settings.checkpoint_enabled:
        return None

    saver = None

    if settings.checkpoint_store == "postgres":
        try:
            import psycopg
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            db_url = settings.database_url.replace("postgresql+asyncpg://", "postgresql://")
            conn_str = _append_query_param(db_url, "connect_timeout", "10")
            conn = await psycopg.AsyncConnection.connect(conn_str)
            await conn.set_autocommit(True)
            saver = AsyncPostgresSaver(conn)
            await saver.setup()
        except Exception as exc:
            logger.warning(f"Postgres checkpointer init failed, falling back to InMemorySaver: {exc}")
            with contextlib.suppress(Exception):
                conn.close()

    if saver is None:
        try:
            from langgraph.checkpoint.memory import InMemorySaver

            saver = InMemorySaver()
        except Exception:
            return None

    if settings.checkpoint_mode == "delta":
        try:
            from agentportcore.engine.infrastructure.checkpoint import DeltaCheckpointDecorator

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
