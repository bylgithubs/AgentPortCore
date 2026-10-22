from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager

import pytest
from agentportcore.engine.infrastructure.postgres.database import DatabaseManager
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine


def _pg_available() -> bool:
    return bool(os.environ.get("DATABASE_URL", ""))


pytestmark = pytest.mark.skipif(not _pg_available(), reason="DATABASE_URL not set")


@pytest.fixture(scope="function")
async def engine() -> AsyncEngine:
    url = os.environ.get("DATABASE_URL", "")
    eng = create_async_engine(url, echo=False)
    from agentportcore.engine.infrastructure.postgres.models import Base as _SandboxBase

    async with eng.begin() as conn:
        await conn.run_sync(_SandboxBase.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest.fixture(scope="function")
async def db_mgr(engine: AsyncEngine) -> DatabaseManager:
    mgr = DatabaseManager()
    mgr._engine = engine
    mgr._session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    @asynccontextmanager
    async def _sess(*, uid=None):
        async with mgr._session_factory() as s:
            try:
                if uid is not None:
                    await s.execute(
                        __import__("sqlalchemy", fromlist=["text"]).text(
                            "SELECT set_config('app.current_user', :uid, false)"
                        ),
                        {"uid": uid},
                    )
                yield s
                await s.commit()
            except Exception:
                await s.rollback()
                raise

    mgr.session = _sess

    @asynccontextmanager
    async def _read_sess(*, uid=None):
        async with mgr._session_factory() as s:
            try:
                if uid is not None:
                    await s.execute(
                        __import__("sqlalchemy", fromlist=["text"]).text(
                            "SELECT set_config('app.current_user', :uid, false)"
                        ),
                        {"uid": uid},
                    )
                yield s
            except Exception:
                await s.rollback()
                raise

    mgr.read_session = _read_sess
    return mgr


@pytest.fixture
def session_id() -> str:
    return f"sess_{uuid.uuid4().hex[:12]}"


@pytest.fixture
def tenant_id() -> str:
    return f"t_{uuid.uuid4().hex[:8]}"


@pytest.fixture
def repo(db_mgr: DatabaseManager):
    from agentportcore.engine.infrastructure.postgres.sandbox_repository import PostgresSandboxSessionRepository

    return PostgresSandboxSessionRepository(db_manager=db_mgr)


@pytest.mark.asyncio
async def test_save_and_list_by_tenant(repo, tenant_id, session_id):
    await repo.save_session(
        session_id,
        {
            "tenant_id": tenant_id,
            "uid": "user_abc",
            "thread_id": "thread_xyz",
            "mode": "local",
            "workdir": "/tmp/test_workdir",
        },
    )

    sessions = await repo.list_by_tenant(tenant_id, limit=10)
    assert len(sessions) >= 1
    found = next((s for s in sessions if s["session_id"] == session_id), None)
    assert found is not None
    assert found["uid"] == "user_abc"
    assert found["mode"] == "local"
    assert found["workdir"] == "/tmp/test_workdir"
    assert found["is_active"] is True


@pytest.mark.asyncio
async def test_add_history_and_get_history(repo, tenant_id, session_id):
    await repo.save_session(
        session_id,
        {
            "tenant_id": tenant_id,
            "uid": "u1",
            "mode": "docker",
            "workdir": "/w",
        },
    )

    for i, (cmd, rc) in enumerate(
        [
            ("echo hello", 0),
            ("ls -la", 0),
            ("cat notfound.txt", 1),
        ]
    ):
        await repo.add_history(
            session_id,
            tenant_id,
            {
                "command": cmd,
                "exit_code": rc,
                "stdout": f"stdout_{i}",
                "stderr": f"stderr_{i}" if rc != 0 else "",
                "execution_time_ms": 100 + i * 50,
            },
        )

    history = await repo.get_history(session_id, offset=0, limit=10)
    assert len(history) == 3
    assert history[0]["command"] == "cat notfound.txt"
    assert history[0]["exit_code"] == 1
    assert history[0]["stderr"] == "stderr_2"
    assert history[1]["command"] == "ls -la"
    assert history[2]["command"] == "echo hello"

    page = await repo.get_history(session_id, offset=1, limit=1)
    assert len(page) == 1
    assert page[0]["command"] == "ls -la"


@pytest.mark.asyncio
async def test_mark_destroyed(repo, tenant_id, session_id):
    await repo.save_session(
        session_id,
        {
            "tenant_id": tenant_id,
            "uid": "u1",
            "mode": "local",
        },
    )
    await repo.mark_destroyed(session_id, tenant_id)

    sessions = await repo.list_by_tenant(tenant_id)
    found = next((s for s in sessions if s["session_id"] == session_id), None)
    assert found is not None
    assert found["is_active"] is False


@pytest.mark.asyncio
async def test_upsert_save_session(repo, tenant_id, session_id):
    await repo.save_session(
        session_id,
        {
            "tenant_id": tenant_id,
            "uid": "u1",
            "mode": "local",
            "workdir": "/v1",
        },
    )
    await repo.save_session(
        session_id,
        {
            "tenant_id": tenant_id,
            "uid": "u1",
            "mode": "local",
            "workdir": "/v2_updated",
        },
    )

    sessions = await repo.list_by_tenant(tenant_id)
    found = [s for s in sessions if s["session_id"] == session_id]
    assert len(found) == 1
    assert found[0]["workdir"] == "/v2_updated"


@pytest.mark.asyncio
async def test_tenant_isolation(repo, tenant_id):
    sid_a = f"sess_a_{uuid.uuid4().hex[:8]}"
    sid_b = f"sess_b_{uuid.uuid4().hex[:8]}"
    other_tenant = f"other_{uuid.uuid4().hex[:8]}"

    await repo.save_session(sid_a, {"tenant_id": tenant_id, "uid": "u1", "mode": "local"})
    await repo.save_session(sid_b, {"tenant_id": other_tenant, "uid": "u2", "mode": "local"})

    tenant_sessions = await repo.list_by_tenant(tenant_id)
    other_sessions = await repo.list_by_tenant(other_tenant)

    tenant_ids = {s["session_id"] for s in tenant_sessions}
    other_ids = {s["session_id"] for s in other_sessions}
    assert sid_a in tenant_ids
    assert sid_b not in tenant_ids
    assert sid_b in other_ids
    assert sid_a not in other_ids
