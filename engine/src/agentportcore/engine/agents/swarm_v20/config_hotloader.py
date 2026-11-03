"""PG 动态配置 + Redis Pub/Sub 热重载完整实现.

管道:
  1. PG 表变更 → pg_notify('swarm_v20_config_changed', ...) via LISTEN/NOTIFY
  2. PG NOTIFY → 调用 graph_registry.invalidate_all() (内部已通过 Redis Pub/Sub 跨 worker 广播)
  3. graph_registry 清空 → 下一次各 Agent get_graph() / build_swarm_graph() 时自动重建 → 新 PG 配置生效

注意: PG LISTEN 需要 psycopg 同步/异步连接, 不能用 HTTP API;
      触发 pg_notify 的方式推荐在 Alembic migration 里加 trigger, 或在后端写 API endpoint 时手动调.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from loguru import logger


PG_NOTIFY_CHANNEL = "swarm_v20_config_changed"
PG_TABLES = [
    "parallel_groups_v20",
    "agent_prompts_v20",
    "tool_acl_v20",
]
REDIS_CHANNEL = "swarm_v20:config_reload"


async def start_pg_hotloader(database_url: str | None = None) -> asyncio.Task | None:
    """启动 PG→graph_registry 热重载后台任务.

    通过 psycopg 异步连接 LISTEN PG_NOTIFY_CHANNEL; 收到 NOTIFY 时:
      1. 打印变更 payload (JSON)
      2. graph_registry.invalidate_all() — 让所有 worker 的 graph 缓存作废

    任何连接错误都静默降级 (仅 warn), 不影响主流程.
    Redis 不可用时 InMemoryBackend 会 fallback, 仅当前 worker 生效.
    """
    if not database_url:
        logger.info("[swarm_hotloader] No database_url — hotloader disabled")
        return None

    psycopg_url = database_url.replace("postgresql+asyncpg://", "postgresql://")
    psycopg_url = psycopg_url.replace("postgresql+psycopg://", "postgresql://")

    task = asyncio.create_task(_pg_listener_loop(psycopg_url))
    return task


async def _pg_listener_loop(psycopg_url: str) -> None:
    """PG LISTEN 长轮询 loop — 断开自动重连 (指数退避)."""
    from psycopg import AsyncConnection

    backoff = 1.0
    max_backoff = 30.0

    while True:
        try:
            async with await AsyncConnection.connect(psycopg_url) as conn:
                async with conn.cursor() as cur:
                    await cur.execute(f"LISTEN {PG_NOTIFY_CHANNEL}")
                    logger.info(f"[swarm_hotloader] Listening on PG channel '{PG_NOTIFY_CHANNEL}' ✅")

                gen = conn.notifies()
                async for notify in gen:
                    await _handle_pg_notify(notify)
                    backoff = 1.0
        except asyncio.CancelledError:
            logger.info("[swarm_hotloader] Cancelled — shutting down")
            raise
        except Exception as exc:
            logger.warning(f"[swarm_hotloader] PG LISTEN disconnected: {exc}, retry in {backoff}s")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, max_backoff)


async def _handle_pg_notify(notify: Any) -> None:
    """收到 PG NOTIFY 时调用 graph_registry.invalidate_all()."""
    try:
        payload = json.loads(notify.payload) if notify.payload else {}
    except Exception:
        payload = {"raw": notify.payload}

    logger.info(
        f"[swarm_hotloader] PG NOTIFY received: channel={notify.channel!r} "
        f"pid={notify.pid} payload={payload}"
    )

    try:
        from agentportcore.engine.agents.base import graph_registry
        await graph_registry.invalidate_all()
        logger.info("[swarm_hotloader] graph_registry.invalidate_all() ✅ — next build_swarm_graph() will rebuild")
    except Exception as exc:
        logger.error(f"[swarm_hotloader] graph_registry.invalidate_all() failed: {exc}")


async def trigger_pg_notify(database_url: str | None, table: str, operation: str, row_id: str | None = None) -> None:
    """手动触发 pg_notify — 用于 Alembic migration / API endpoint 调用.

    生产环境推荐在 PG 表上建 trigger 自动调用 pg_notify, 这里提供手动触发能力.
    """
    if not database_url:
        return

    psycopg_url = database_url.replace("postgresql+asyncpg://", "postgresql://")
    psycopg_url = psycopg_url.replace("postgresql+psycopg://", "postgresql://")

    payload = json.dumps({"table": table, "operation": operation, "row_id": row_id})

    from psycopg import AsyncConnection

    async with await AsyncConnection.connect(psycopg_url) as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                f"SELECT pg_notify(%s, %s)",
                (PG_NOTIFY_CHANNEL, payload),
            )
        await conn.commit()

    logger.info(f"[swarm_hotloader] pg_notify sent: table={table!r}, op={operation!r}")


def build_pg_trigger_sql() -> str:
    """返回可直接在 PG 执行的 CREATE TRIGGER SQL — 为三张表加变更自动 NOTIFY."""
    funcs = []
    triggers = []
    for table in PG_TABLES:
        funcs.append(f"""
CREATE OR REPLACE FUNCTION agentportcore.fn_notify_{table}()
RETURNS trigger AS $$
BEGIN
  PERFORM pg_notify('{PG_NOTIFY_CHANNEL}', json_build_object(
    'table', TG_TABLE_NAME,
    'operation', TG_OP,
    'row_id', CASE WHEN TG_OP IN ('INSERT', 'UPDATE') THEN NEW.id::text ELSE OLD.id::text END
  )::text);
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;
""")
        triggers.append(f"""
DROP TRIGGER IF EXISTS trg_notify_{table} ON agentportcore.{table};
CREATE TRIGGER trg_notify_{table}
  AFTER INSERT OR UPDATE OR DELETE ON agentportcore.{table}
  FOR EACH ROW EXECUTE FUNCTION agentportcore.fn_notify_{table}();
""")
    return "\n".join(funcs) + "\n" + "\n".join(triggers)