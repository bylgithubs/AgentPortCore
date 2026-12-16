from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from agentportcore.engine.config.settings import get_settings
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


def utc_now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


async def _apply_rls_context(session: AsyncSession, uid: str | None) -> None:
    """7.6.1 注入 RLS / 租户隔离上下文到当前 DB 会话 (仅 PostgreSQL 生效).

    - 显式传入 uid 时优先使用 (兼容现有调用方);
    - 否则从 ContextVar 读取当前认证用户与租户 (HTTP 路径经 deps/auth / TenantContextMiddleware 写入);
    - schema_isolation_enabled 时设置 search_path 到租户独立 schema (SET LOCAL, 事务结束自动恢复, 连接归还干净);
    - 无任何上下文时不注入, 兼容后台任务 / CLI, 不破坏现有行为;
    - 受 settings.rls_auto_inject_enabled 开关控制; 非 PG 环境 (sqlite 测试) 无操作.
    """
    settings = get_settings()
    user_id: str | None = uid
    tenant_id: str | None = None
    if user_id is None:
        if not settings.rls_auto_inject_enabled:
            return
        try:
            from agentportcore.engine.server import middleware as _mw
        except Exception:
            return
        u = _mw.current_user.get()
        if u is not None:
            user_id = getattr(u, "uid", None)
        try:
            tenant = _mw.current_tenant.get()
        except LookupError:
            tenant = None
        if tenant is not None:
            tenant_id = getattr(tenant, "tenant_id", None)
    if user_id is None and tenant_id is None:
        return
    try:
        is_pg = "postgres" in str(session.bind.dialect.name)
    except Exception:
        is_pg = False
    if not is_pg:
        return
    if tenant_id is not None:
        await session.execute(
            text("SELECT set_config('app.current_tenant', :tid, false)"), {"tid": str(tenant_id)}
        )
        if settings.schema_isolation_enabled:
            from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
                get_tenant_schema,
            )
            schema = get_tenant_schema(tenant_id)
            await session.execute(
                text(f'SET LOCAL search_path TO "{schema}", agentportcore, public')
            )
    if user_id is not None:
        await session.execute(
            text("SELECT set_config('app.current_user', :uid, false)"), {"uid": str(user_id)}
        )

class DatabaseManager:
    _instance: DatabaseManager | None = None

    def __new__(cls) -> DatabaseManager:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if hasattr(self, "_engine"):
            return
        self._engine = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None
        self._lock: asyncio.Lock | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    @staticmethod
    def _resolve_url() -> str:
        import os

        return (
            os.environ.get("AGENTPORTCORE_DB_URL")
            or os.environ.get("AGENTPORTCORE_DATABASE_URL")
            or os.environ.get("DATABASE_URL", "")
            or get_settings().database_url
        )

    @classmethod
    def reset(cls) -> None:
        if cls._instance is not None:
            try:
                import asyncio

                inst = cls._instance
                if inst._engine is not None:
                    try:
                        loop = asyncio.get_event_loop()
                        if loop.is_running():
                            loop.create_task(inst.close())
                        else:
                            loop.run_until_complete(inst.close())
                    except Exception:
                        pass
            except Exception:
                pass
            cls._instance = None

    @staticmethod
    def is_available(timeout: float = 1.0) -> bool:
        try:
            url = DatabaseManager._resolve_url()
            if url.startswith("sqlite"):
                return True
            from sqlalchemy import make_url

            u = make_url(url)
            host = u.host or "localhost"
            port = u.port or 5432
            import socket

            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(timeout)
            try:
                return s.connect_ex((host, port)) == 0
            finally:
                s.close()
        except Exception:
            return False

    async def ensure_initialized(self) -> None:
        current_loop = asyncio.get_running_loop()
        if self._engine is not None and self._loop is not None and current_loop is not self._loop:
            from loguru import logger as _logger

            _logger.debug("Engine bound to a different event loop — recreating")
            self._engine = None
            self._session_factory = None
            self._lock = None
            self._loop = None
        if self._engine is not None:
            return
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._engine is not None:
                return
            import os as _os

            _url_from_env = _os.environ.get("AGENTPORTCORE_DB_URL") or _os.environ.get("DATABASE_URL", "")
            if _url_from_env:
                url = _url_from_env
            else:
                url = get_settings().database_url
            is_sqlite = url.startswith("sqlite")
            engine_kwargs: dict[str, object] = {"echo": False}
            if not is_sqlite:
                settings = get_settings()
                engine_kwargs.update(
                    {
                        "pool_size": settings.database_pool_size,
                        "max_overflow": settings.database_max_overflow,
                        "pool_pre_ping": settings.database_pool_pre_ping,
                        "pool_recycle": settings.database_pool_recycle_seconds,
                    }
                )
            self._engine = create_async_engine(url, **engine_kwargs)

            if not is_sqlite:
                try:
                    from pgvector.asyncpg import register_vector as _register_pgvector_codec
                    from pgvector.sqlalchemy.vector import VECTOR as _PGVECTOR_TYPE

                    _orig_bind_proc = _PGVECTOR_TYPE.bind_processor
                    _orig_result_proc = _PGVECTOR_TYPE.result_processor

                    def _to_vector_str(value):
                        if isinstance(value, (list, tuple)):
                            return f"[{','.join(str(x) for x in value)}]"
                        return value

                    def _from_vector_str(value):
                        if isinstance(value, str) and value.startswith("["):
                            import ast as _ast
                            try:
                                return _ast.literal_eval(value)
                            except Exception:
                                return value
                        return value

                    def _patched_bind_proc(self, dialect):
                        driver = (dialect.name or "") + str(getattr(dialect, "driver", ""))

                        def process(value):
                            if value is None:
                                return None
                            if "asyncpg" in driver:
                                return _to_vector_str(value)
                            return _orig_bind_proc(self, dialect)(value)

                        return process

                    def _patched_result_proc(self, dialect, coltype):
                        driver = (dialect.name or "") + str(getattr(dialect, "driver", ""))

                        def process(value):
                            if value is None:
                                return None
                            if "asyncpg" in driver:
                                return _from_vector_str(value)
                            return _orig_result_proc(self, dialect, coltype)(value)

                        return process

                    _PGVECTOR_TYPE.bind_processor = _patched_bind_proc
                    _PGVECTOR_TYPE.result_processor = _patched_result_proc
                    @event.listens_for(self._engine, "async_connect")
                    async def _on_asyncpg_connect(dbapi_connection, connection_record):
                        try:
                            await _register_pgvector_codec(dbapi_connection)
                        except Exception:
                            pass
                except Exception:
                    pass

            statement_timeout_ms = 30000
            try:
                statement_timeout_ms = get_settings().database_statement_timeout_ms
            except Exception:
                pass

            app_tenant_id = _os.environ.get("PG_APP_TENANT_ID", "global")
            app_key = _os.environ.get("PG_APP_KEY", "")

            @event.listens_for(self._engine.sync_engine, "connect")
            def _set_session_security(dbapi_connection, connection_record):
                try:
                    cursor = dbapi_connection.cursor()
                    cursor.execute(f"SET statement_timeout = {statement_timeout_ms}")
                    cursor.execute(f"SET app.tenant_id = '{app_tenant_id}'")
                    cursor.execute("SET search_path TO agentportcore, public")
                    if app_key:
                        cursor.execute(f"SET app.key = '{app_key}'")
                    cursor.close()
                except Exception:
                    pass

            @event.listens_for(self._engine.sync_engine, "before_cursor_execute")
            def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
                try:
                    import time as _time

                    conn.info.setdefault("_query_start_times", []).append(
                        (_time.monotonic(), statement)
                    )
                except Exception:
                    pass

            @event.listens_for(self._engine.sync_engine, "after_cursor_execute")
            def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
                try:
                    import time as _time

                    times = conn.info.get("_query_start_times") or []
                    if not times:
                        return
                    start, _ = times.pop()
                    elapsed_ms = (_time.monotonic() - start) * 1000
                    try:
                        threshold = get_settings().slow_query_threshold_ms
                    except Exception:
                        threshold = 1000
                    if elapsed_ms >= threshold:
                        from loguru import logger as _sq_logger

                        _sq_logger.warning(
                            f"[SlowQuery] {elapsed_ms:.0f}ms >= {threshold}ms | "
                            f"query={(statement or '')[:200]}"
                        )
                except Exception:
                    pass

            self._session_factory = async_sessionmaker(
                self._engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )
            self._loop = asyncio.get_running_loop()

            try:
                from loguru import logger as _logger

                migrated = False
                try:
                    import subprocess as _sp
                    import sys as _sys
                    from pathlib import Path as _Path

                    _here = _Path(__file__).resolve().parent
                    _project_root = _here
                    for _parent in (_here, *_here.parents):
                        if (_parent / "alembic.ini").is_file():
                            _project_root = _parent
                            break
                    _alembic_cfg_path = _project_root / "alembic.ini"
                    _sync_url = url.replace("+asyncpg://", "+psycopg://").replace("+asyncpg", "+psycopg")

                    _logger.debug(f"Alembic subprocess: cwd={_project_root}, cfg={_alembic_cfg_path}, url={_sync_url}")

                    def _run_alembic():
                        return _sp.run(
                            [
                                _sys.executable, "-m", "alembic",
                                "-c", str(_alembic_cfg_path),
                                "-x", f"sqlalchemy.url={_sync_url}",
                                "upgrade", "head",
                            ],
                            cwd=str(_project_root),
                            capture_output=True,
                            text=True,
                            timeout=120,
                        )

                    _result = await asyncio.get_event_loop().run_in_executor(None, _run_alembic)
                    if _result.returncode == 0:
                        _logger.info("Schema migrated via Alembic upgrade head (subprocess)")
                        migrated = True
                    else:
                        _logger.warning(f"Alembic subprocess failed (exit {_result.returncode})")
                        _logger.warning(f"  stdout: {_result.stdout.strip()[:300]}")
                        _logger.warning(f"  stderr: {_result.stderr.strip()[:500]}")
                except Exception as _alembic_exc:
                    _logger.warning(f"Alembic migration skipped: {_alembic_exc}")

                if migrated:
                    _logger.debug("Alembic applied, running create_all() to fill any remaining missing tables")

                def _patch_vector_columns_for_create_all(sync_conn) -> None:
                    is_pg = "postgres" in sync_conn.engine.url.drivername
                    if not is_pg:
                        return
                    try:
                        from sqlalchemy import text as _sa_text
                        row = sync_conn.execute(
                            _sa_text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
                        ).scalar()
                        if row:
                            return
                        import sqlalchemy as _sa
                        from sqlalchemy.dialects.postgresql import ARRAY as _PG_ARRAY
                        _patched = 0
                        for _tbl in Base.metadata.tables.values():
                            for _col in _tbl.columns:
                                if _col.name == "embedding":
                                    _col.type = _PG_ARRAY(_sa.Float())
                                    _patched += 1
                        if _patched:
                            _logger.warning(f"pgvector extension missing — degraded {_patched} Vector columns to FLOAT ARRAY (create_all fallback)")
                    except Exception:
                        pass

                def _ensure_config_change_triggers(sync_conn) -> None:
                    is_pg = "postgres" in sync_conn.engine.url.drivername
                    if not is_pg:
                        return
                    try:
                        sync_conn.execute(text(
                            "CREATE OR REPLACE FUNCTION agentportcore.trigger_config_change() "
                            "RETURNS trigger AS $$\n"
                            "BEGIN\n"
                            "    PERFORM pg_notify('config_change', json_build_object(\n"
                            "        'table', TG_TABLE_NAME,\n"
                            "        'op', TG_OP,\n"
                            "        'config_group', COALESCE(NEW.config_group, OLD.config_group),\n"
                            "        'version', COALESCE(NEW.version, OLD.version)\n"
                            "    )::text);\n"
                            "    RETURN NULL;\n"
                            "END;\n"
                            "$$ LANGUAGE plpgsql;"
                        ))
                        for _tbl_name in ("unified_runtime_config", "unified_config"):
                            _exists = sync_conn.execute(
                                text(f"SELECT to_regclass('agentportcore.{_tbl_name}')")
                            ).scalar()
                            if not _exists:
                                continue
                            sync_conn.execute(text(
                                f"DROP TRIGGER IF EXISTS trg_{_tbl_name}_config_change "
                                f"ON agentportcore.{_tbl_name};"
                            ))
                            sync_conn.execute(text(
                                f"CREATE TRIGGER trg_{_tbl_name}_config_change "
                                f"AFTER INSERT OR UPDATE OR DELETE ON agentportcore.{_tbl_name} "
                                f"FOR EACH ROW EXECUTE FUNCTION agentportcore.trigger_config_change();"
                            ))
                    except Exception as _trg_exc:
                        _logger.warning(f"config_change trigger ensure skipped: {_trg_exc}")

                async with self._engine.begin() as conn:
                    await conn.run_sync(_patch_vector_columns_for_create_all)
                    await conn.run_sync(Base.metadata.create_all)
                    await conn.run_sync(_ensure_config_change_triggers)
                if not migrated:
                    try:
                        import subprocess as _sp_stamp
                        import sys as _sys_stamp
                        from pathlib import Path as _Path_stamp

                        async with self._engine.begin() as _vconn:
                            _has_ver = await _vconn.scalar(
                                text("SELECT to_regclass('agentportcore.alembic_version')")
                            )
                        if not _has_ver:
                            _here_s = _Path_stamp(__file__).resolve().parent
                            _root_s = _here_s
                            for _p in (_here_s, *_here_s.parents):
                                if (_p / "alembic.ini").is_file():
                                    _root_s = _p
                                    break
                            _cfg_s = _root_s / "alembic.ini"
                            _url_s = url.replace("+asyncpg://", "+psycopg://").replace("+asyncpg", "+psycopg")
                            _r = await asyncio.get_event_loop().run_in_executor(
                                None,
                                lambda: _sp_stamp.run(
                                    [_sys_stamp.executable, "-m", "alembic",
                                     "-c", str(_cfg_s), "-x", f"sqlalchemy.url={_url_s}",
                                     "stamp", "head"],
                                    cwd=str(_root_s), capture_output=True, text=True, timeout=60,
                                ),
                            )
                            if _r.returncode == 0:
                                _logger.info("Fresh schema stamped to Alembic head (create_all bootstrap)")
                            else:
                                _logger.warning(f"Alembic stamp head failed: {_r.stderr.strip()[:300]}")
                    except Exception as _stamp_exc:
                        _logger.warning(f"Alembic stamp skipped: {_stamp_exc}")
                if migrated:
                    _logger.info("Schema ensured (Alembic upgrade head applied + create_all graceful fallback)")
                else:
                    _logger.info("Schema ensured (create_all graceful fallback — Alembic skipped/failed)")
            except Exception as _exc:
                from loguru import logger as _logger

                _logger.warning(f"Schema init skipped (may already exist): {_exc}")

    @asynccontextmanager
    async def session(self, *, uid: str | None = None) -> AsyncIterator[AsyncSession]:
        await self.ensure_initialized()
        async with self._session_factory() as session:
            try:
                await _apply_rls_context(session, uid)
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    @asynccontextmanager
    async def read_session(self, *, uid: str | None = None) -> AsyncIterator[AsyncSession]:
        await self.ensure_initialized()
        async with self._session_factory() as session:
            try:
                await _apply_rls_context(session, uid)
                yield session
            except Exception:
                await session.rollback()
                raise

    async def close(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None


db_manager = DatabaseManager()