"""PgPersistentEventBus DB replay 集成测试。

前置条件：Postgres 可用
    DATABASE_URL=postgresql+asyncpg://postgres:ahex@localhost:5432/ahex

run_events 表由 Alembic migration m1n2o3p4q5r6 在 DB 初始化时自动创建；
此测试文件只在本地/CI 有 Postgres 时运行（conftest.py PG_AVAILABLE 标记）。

⚠️ 关键：此文件 override 全局 event_loop fixture 为 module-scope，
   因为 db_manager.engine 是 event-loop 绑定的单例，
   PgPersistentEventBus 内部 asyncio.create_task 也必须在同一个 loop 中执行。
"""

from __future__ import annotations

import asyncio

import pytest
from agentportcore.engine.infrastructure.event_bus.pg_event_bus import PgPersistentEventBus
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.integration,
    pytest.mark.skipif(not PG_AVAILABLE, reason="Postgres not available"),
]


@pytest.fixture(scope="function")
async def pg_bus():
    from agentportcore.engine.infrastructure.postgres.database import db_manager

    async with db_manager.session() as db:
        await db.execute(
            text("""
            CREATE TABLE IF NOT EXISTS run_events (
                id SERIAL PRIMARY KEY,
                run_id VARCHAR(64) NOT NULL,
                seq INTEGER NOT NULL,
                event_type VARCHAR(128) NOT NULL,
                payload JSONB NOT NULL,
                thread_id VARCHAR(64),
                created_at TIMESTAMPTZ DEFAULT NOW(),
                UNIQUE (run_id, seq)
            )
        """)
        )
        await db.execute(text("TRUNCATE run_events"))
        await db.commit()

    bus = PgPersistentEventBus()
    yield bus

    await asyncio.sleep(0.5)
    async with db_manager.session() as db:
        await db.execute(text("TRUNCATE run_events"))
        await db.commit()


async def test_pg_bus_persists_events_to_db(pg_bus):
    from agentportcore.engine.infrastructure.postgres.database import db_manager

    run_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"

    await pg_bus.publish(run_id, "ev_a", {"x": 1})
    await pg_bus.publish(run_id, "ev_b", {"x": 2})

    await asyncio.sleep(0.5)

    async with db_manager.read_session() as db:
        rows = (
            await db.execute(
                text("SELECT seq, event_type, payload FROM run_events WHERE run_id = :run_id ORDER BY seq"),
                {"run_id": run_id},
            )
        ).fetchall()

    assert len(rows) == 2
    assert rows[0][0] == 1
    assert rows[0][1] == "ev_a"
    assert rows[1][0] == 2
    assert rows[1][1] == "ev_b"


async def test_pg_bus_replay_from_db_resume_seq_filter(pg_bus):
    run_id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"

    await pg_bus.publish(run_id, "ev_1", {"v": 1})
    await pg_bus.publish(run_id, "ev_2", {"v": 2})
    await pg_bus.publish(run_id, "ev_3", {"v": 3})
    await asyncio.sleep(0.5)

    q = await pg_bus.subscribe_queue(run_id, resume_from_seq=1)

    replayed = []
    for _ in range(2):
        replayed.append(await asyncio.wait_for(q.get(), timeout=3))

    assert [e.seq for e in replayed] == [2, 3]
    assert replayed[0].event_type == "ev_2"


async def test_pg_bus_resume_zero_replays_all(pg_bus):
    run_id = "cccccccc-cccc-cccc-cccc-cccccccccccc"

    for i in range(5):
        await pg_bus.publish(run_id, f"ev_{i + 1}", {"i": i})
    await asyncio.sleep(0.5)

    q = await pg_bus.subscribe_queue(run_id, resume_from_seq=0)

    replayed = []
    for _ in range(5):
        replayed.append(await asyncio.wait_for(q.get(), timeout=3))

    assert [e.seq for e in replayed] == [1, 2, 3, 4, 5]


async def test_pg_bus_resume_none_no_replay(pg_bus):
    run_id = "dddddddd-dddd-dddd-dddd-dddddddddddd"

    for i in range(3):
        await pg_bus.publish(run_id, f"pre_{i}", {})
    await asyncio.sleep(0.5)

    q = await pg_bus.subscribe_queue(run_id, resume_from_seq=None)

    await pg_bus.publish(run_id, "post_event", {"key": "val"})

    event = await asyncio.wait_for(q.get(), timeout=3)
    assert event.event_type == "post_event"
    assert event.seq == 4
