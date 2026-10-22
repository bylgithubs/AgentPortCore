from __future__ import annotations

from datetime import UTC, datetime

from agentportcore.engine.domain.ports.agent_stats_repository import AgentStatsRepositoryPort
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import AgentMarketStats
from loguru import logger
from sqlalchemy import select


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class PostgresAgentStatsRepository(AgentStatsRepositoryPort):
    """基于 PostgreSQL 的 Agent Market 统计持久化

    使用 UPSERT 语义：同一 agent_id 每次 run 完成时累加计数。
    """

    async def upsert(
        self,
        agent_id: str,
        *,
        success: bool,
        latency_ms: int,
        tokens: int,
    ) -> None:
        now = _utcnow()
        async with db_manager.session() as session:
            result = await session.execute(
                select(AgentMarketStats).where(AgentMarketStats.agent_id == agent_id).with_for_update()
            )
            row = result.scalar_one_or_none()

            if row is None:
                row = AgentMarketStats(
                    agent_id=agent_id,
                    total_calls=1,
                    successes=1 if success else 0,
                    total_latency_ms=latency_ms,
                    total_tokens=tokens,
                    last_success_at=now if success else None,
                    last_failure_at=None if success else now,
                )
                session.add(row)
            else:
                row.total_calls += 1
                row.successes += 1 if success else 0
                row.total_latency_ms += latency_ms
                row.total_tokens += tokens
                if success:
                    row.last_success_at = now
                else:
                    row.last_failure_at = now
                row.updated_at = now

    async def load_all(self) -> dict[str, dict]:
        async with db_manager.read_session() as session:
            result = await session.execute(select(AgentMarketStats))
            rows = result.scalars().all()

        return {
            row.agent_id: {
                "total_calls": row.total_calls,
                "successes": row.successes,
                "total_latency_ms": row.total_latency_ms,
                "total_tokens": row.total_tokens,
            }
            for row in rows
        }


class InMemoryAgentStatsRepository(AgentStatsRepositoryPort):
    """开发/测试用的内存实现"""

    def __init__(self) -> None:
        self._data: dict[str, dict] = {}

    async def upsert(
        self,
        agent_id: str,
        *,
        success: bool,
        latency_ms: int,
        tokens: int,
    ) -> None:
        stats = self._data.setdefault(
            agent_id,
            {
                "total_calls": 0,
                "successes": 0,
                "total_latency_ms": 0,
                "total_tokens": 0,
            },
        )
        stats["total_calls"] += 1
        if success:
            stats["successes"] += 1
        stats["total_latency_ms"] += latency_ms
        stats["total_tokens"] += tokens

    async def load_all(self) -> dict[str, dict]:
        return dict(self._data)


_repo: AgentStatsRepositoryPort | None = None


def get_agent_stats_repository() -> AgentStatsRepositoryPort:
    global _repo
    if _repo is None:
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        if settings.database_url.startswith("sqlite"):
            _repo = InMemoryAgentStatsRepository()
        else:
            _repo = PostgresAgentStatsRepository()
    return _repo


async def flush_agent_stats_safely(stats: dict[str, dict], repo: AgentStatsRepositoryPort | None = None) -> None:
    """批量 flush 内存 stats 到数据库。失败只打日志不抛。"""
    if not stats:
        return
    repo = repo or get_agent_stats_repository()
    for agent_id, s in stats.items():
        try:
            calls = s.get("total_calls", 0)
            if calls == 0:
                continue
            avg_latency = int(s.get("total_latency_ms", 0) / max(calls, 1))
            await repo.upsert(
                agent_id,
                success=s.get("successes", 0) == calls,
                latency_ms=avg_latency,
                tokens=s.get("total_tokens", 0),
            )
        except Exception as exc:
            logger.warning(f"flush agent stats for {agent_id} failed: {exc}")
