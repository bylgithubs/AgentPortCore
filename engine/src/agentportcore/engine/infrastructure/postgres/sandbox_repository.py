from __future__ import annotations

from typing import Any


class PostgresSandboxSessionRepository:
    """Sandbox 会话持久化仓储（PostgreSQL / SQLAlchemy）。

    负责将 SandboxSession 元数据 + 命令历史持久化到 Postgres，
    支持服务重启后恢复历史会话。

    不承担运行态恢复（恢复 active sandbox 需要容器/进程重建），
    只持久化 session 元数据和 command history。
    """

    def __init__(self, db_manager: Any | None = None) -> None:
        if db_manager is not None:
            self._db = db_manager
        else:
            from agentportcore.engine.infrastructure.postgres.database import db_manager as _global

            self._db = _global

    async def save_session(self, session_id: str, data: dict[str, Any]) -> None:
        from agentportcore.engine.infrastructure.postgres.models import SandboxSessionRecord
        from sqlalchemy.dialects.postgresql import insert

        record = {
            "session_id": session_id,
            "tenant_id": data.get("tenant_id", "default"),
            "uid": data.get("uid"),
            "thread_id": data.get("thread_id"),
            "mode": data.get("mode", "local"),
            "workdir": data.get("workdir"),
            "is_active": True,
            "extra_metadata": {
                k: v
                for k, v in data.items()
                if k not in {"session_id", "tenant_id", "uid", "thread_id", "mode", "workdir"}
            },
        }
        async with self._db.session() as db:
            stmt = (
                insert(SandboxSessionRecord)
                .values(**record)
                .on_conflict_do_update(
                    index_elements=["session_id"],
                    set_={k: v for k, v in record.items() if k != "session_id"},
                )
            )
            await db.execute(stmt)

    async def mark_destroyed(self, session_id: str, tenant_id: str | None = None) -> None:
        from agentportcore.engine.infrastructure.postgres.models import SandboxSessionRecord
        from sqlalchemy import update

        async with self._db.session() as db:
            stmt = (
                update(SandboxSessionRecord)
                .where(SandboxSessionRecord.session_id == session_id)
                .values(is_active=False)
            )
            await db.execute(stmt)

    async def add_history(self, session_id: str, tenant_id: str, data: dict[str, Any]) -> None:
        from agentportcore.engine.infrastructure.postgres.models import SandboxCommandHistory

        async with self._db.session() as db:
            db.add(
                SandboxCommandHistory(
                    session_id=session_id,
                    tenant_id=tenant_id or "default",
                    command=data.get("command", "")[:2000],
                    exit_code=data.get("exit_code"),
                    stdout=data.get("stdout", "")[:4000],
                    stderr=data.get("stderr", "")[:1000],
                    execution_time_ms=data.get("execution_time_ms"),
                )
            )
            await db.flush()

    async def list_by_tenant(self, tenant_id: str, limit: int = 100) -> list[dict[str, Any]]:
        from agentportcore.engine.infrastructure.postgres.models import SandboxSessionRecord
        from sqlalchemy import select

        async with self._db.read_session() as db:
            result = await db.execute(
                select(SandboxSessionRecord)
                .where(SandboxSessionRecord.tenant_id == tenant_id)
                .order_by(SandboxSessionRecord.created_at.desc())
                .limit(limit)
            )
            rows = result.scalars().all()
            return [
                {
                    "session_id": r.session_id,
                    "tenant_id": r.tenant_id,
                    "uid": r.uid,
                    "mode": r.mode,
                    "workdir": r.workdir,
                    "is_active": r.is_active,
                    "command_count": r.command_count,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ]

    async def get_history(self, session_id: str, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        from agentportcore.engine.infrastructure.postgres.models import SandboxCommandHistory
        from sqlalchemy import select

        async with self._db.read_session() as db:
            result = await db.execute(
                select(SandboxCommandHistory)
                .where(SandboxCommandHistory.session_id == session_id)
                .order_by(SandboxCommandHistory.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            rows = result.scalars().all()
            return [
                {
                    "index": i + offset,
                    "command": r.command,
                    "exit_code": r.exit_code,
                    "stdout": r.stdout,
                    "stderr": r.stderr,
                    "execution_time_ms": r.execution_time_ms,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for i, r in enumerate(rows)
            ]
