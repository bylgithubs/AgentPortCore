"""断点恢复链路验证测试。

覆盖：
1. MemoryEventBus.subscribe_queue(resume_from_seq) — seq <= resume 的事件被跳过
2. _shared.sse_stream(resume_from_seq=) — generator 层双重过滤
3. sse 帧格式：event + seq + data + json.dumps
"""

from __future__ import annotations

import asyncio
import json

import pytest
from agentportcore.engine.domain.ports.event_bus import StreamEvent
from agentportcore.engine.infrastructure.event_bus.pg_event_bus import MemoryEventBus
from agentportcore.engine.server.routers._shared import _sse_frame, sse_stream

pytestmark = pytest.mark.asyncio


async def test_memory_eventbus_subscribe_queue_resume_filters_old_events():
    bus = MemoryEventBus()
    run_id = "test-run-1"

    await bus.publish(run_id, "event_a", {"v": 1})
    await bus.publish(run_id, "event_b", {"v": 2})
    await bus.publish(run_id, "event_c", {"v": 3})

    q = await bus.subscribe_queue(run_id, resume_from_seq=1)

    e2 = await asyncio.wait_for(q.get(), timeout=2)
    e3 = await asyncio.wait_for(q.get(), timeout=2)

    assert e2.event_type == "event_b"
    assert e2.seq == 2
    assert e3.event_type == "event_c"
    assert e3.seq == 3


async def test_memory_eventbus_resume_from_zero_returns_all():
    bus = MemoryEventBus()
    run_id = "test-run-2"

    await bus.publish(run_id, "first", {"x": 10})
    await bus.publish(run_id, "second", {"x": 20})

    q = await bus.subscribe_queue(run_id, resume_from_seq=0)

    events = []
    for _ in range(2):
        events.append(await asyncio.wait_for(q.get(), timeout=2))

    assert [e.seq for e in events] == [1, 2]


async def test_sse_frame_format_with_seq():
    frame = _sse_frame("plan_step_completed", {"plan_id": "abc"}, seq=7)
    lines = frame.strip().split("\n")
    assert "event: plan_step_completed" in lines
    assert "seq: 7" in lines
    assert any(l.startswith("data:") for l in lines)
    assert json.dumps({"plan_id": "abc"}) in frame
    assert frame.endswith("\n\n")


async def test_sse_frame_without_seq():
    frame = _sse_frame("connected", {"ok": True})
    lines = frame.strip().split("\n")
    assert "event: connected" in lines
    assert not any(l.startswith("seq:") for l in lines)
    assert any(l.startswith("data:") for l in lines)


async def test_sse_stream_resume_filters_old_events():
    q: asyncio.Queue[StreamEvent] = asyncio.Queue()

    q.put_nowait(StreamEvent(event_type="old", payload={"v": 1}, seq=1))
    q.put_nowait(StreamEvent(event_type="keep", payload={"v": 2}, seq=2))
    q.put_nowait(StreamEvent(event_type="new", payload={"v": 3}, seq=3))

    frames = []

    async def drain():
        async for frame in sse_stream(q, resume_from_seq=1, keepalive=60.0):
            frames.append(frame)
            if len(frames) >= 2:
                break

    await drain()

    assert len(frames) == 2
    assert "seq: 2" in frames[0]
    assert "seq: 3" in frames[1]
    assert "old" not in frames[0] + frames[1]


async def test_sse_stream_sends_keepalive_on_timeout():
    q: asyncio.Queue[StreamEvent] = asyncio.Queue()

    frames = []

    async def drain():
        async for frame in sse_stream(q, keepalive=0.05):
            frames.append(frame)
            if len(frames) >= 2:
                break

    await asyncio.wait_for(drain(), timeout=1.0)

    keepalive_frames = [f for f in frames if f.startswith(":")]
    assert len(keepalive_frames) >= 1
    assert ": keepalive\n\n" in keepalive_frames


async def test_sse_stream_on_connect_first_frame():
    q: asyncio.Queue[StreamEvent] = asyncio.Queue()
    q.put_nowait(StreamEvent(event_type="real_event", payload={}, seq=1))

    frames = []

    async def drain():
        async for frame in sse_stream(q, keepalive=60.0, on_connect="connected", on_connect_payload={"hi": True}):
            frames.append(frame)
            if len(frames) >= 2:
                break

    await drain()

    assert frames[0].startswith("event: connected")
    assert "hi" in frames[0]
    assert frames[1].startswith("event: real_event")


async def test_memory_eventbus_unsubscribe_removes_queue():
    bus = MemoryEventBus()
    run_id = "test-run-3"
    q = await bus.subscribe_queue(run_id)

    assert run_id in bus._subscribers
    assert q in bus._subscribers[run_id]

    await bus.unsubscribe(run_id, q)

    assert run_id not in bus._subscribers or q not in bus._subscribers.get(run_id, set())
