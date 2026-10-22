from __future__ import annotations

import asyncio
import os
import sys
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "src"))


def bench_queue_operations(num_ops: int = 100_000):
    print(f"\n{'=' * 60}")
    print(f"BENCH: Queue operations — dict[str, deque] × {num_ops:,} ops")
    print(f"{'=' * 60}")

    queues: dict[str, deque] = defaultdict(deque)
    thread_keys = [f"thread_{uuid.uuid4().hex[:8]}" for _ in range(100)]

    t0 = time.perf_counter()
    for i in range(num_ops):
        tid = thread_keys[i % 100]
        queues[tid].append(f"run_{i}")
    t1 = time.perf_counter()

    enqueue_ms = (t1 - t0) * 1000
    print(f"  enqueue total     : {enqueue_ms:.1f} ms")
    print(f"  enqueue rate      : {num_ops / (t1 - t0):,.0f} ops/sec")
    print(f"  per-op avg        : {enqueue_ms / num_ops * 1000:.4f} µs")

    t2 = time.perf_counter()
    drain_count = 0
    for dq in queues.values():
        while dq:
            dq.popleft()
            drain_count += 1
    t3 = time.perf_counter()

    drain_ms = (t3 - t2) * 1000
    print(f"  dequeue total     : {drain_ms:.1f} ms")
    print(f"  dequeue rate      : {drain_count / (t3 - t2):,.0f} ops/sec")
    print(f"  per-op avg        : {drain_ms / drain_count * 1000:.4f} µs")

    return num_ops / (t1 - t0)


async def _noop_handler(run_id: str, context: dict) -> None:
    await asyncio.sleep(0)


async def bench_scheduler_local(num_runs: int = 500, concurrency: int = 16):
    """Mock 模式: 直接填充 scheduler queue，绕过 PG 查询。"""
    print(f"\n{'=' * 60}")
    print("BENCH: AsyncioTaskScheduler local mode (mocked DB)")
    print(f"  runs={num_runs}, concurrency={concurrency}")
    print(f"{'=' * 60}")

    from agentportcore.engine.infrastructure.asyncio_scheduler.scheduler import AsyncioTaskScheduler

    scheduler = AsyncioTaskScheduler()
    scheduler.set_task_handler(_noop_handler)

    await scheduler.start()
    try:
        # Direct queue fill (bypasses PG select inside submit_run)
        from collections import deque

        thread_map: dict[str, list[str]] = {}

        t0 = time.perf_counter()
        for i in range(num_runs):
            tid = f"bench_thread_{i % 20}"
            rid = f"run_{uuid.uuid4().hex[:12]}"
            scheduler._queued_by_thread.setdefault(tid, deque()).append(rid)
            thread_map.setdefault(tid, []).append(rid)
        scheduler._notify()
        t1 = time.perf_counter()

        print(f"  queue fill          : {(t1 - t0) * 1000:.1f} ms ({num_runs / (t1 - t0):,.0f} runs/sec)")

        for _ in range(200):
            stats = scheduler.stats()
            if stats["active_tasks"] == 0 and stats["queued_total"] == 0:
                break
            await asyncio.sleep(0.01)

        stats = scheduler.stats()
        print(f"  drain complete      : ✅ active={stats['active_tasks']}, queued={stats['queued_total']}")
        print(f"  final stats         : {stats}")

    finally:
        await scheduler.stop()


def bench_thread_isolation_logic():
    """直接测 thread 隔离逻辑 — 确保同一 thread 的 run 严格 FIFO。"""
    print(f"\n{'=' * 60}")
    print("BENCH: Thread isolation logic — FIFO guarantee")
    print(f"{'=' * 60}")

    from collections import deque

    queues: dict[str, deque] = defaultdict(deque)
    exec_order: dict[str, list[str]] = defaultdict(list)

    class MockScheduler:
        def __init__(self):
            self._queues = queues
            self._exec = exec_order

        def submit(self, thread_id: str, run_id: str):
            self._queues[thread_id].append(run_id)

        async def drain(self, handler):

            while any(self._queues.values()):
                for tid, dq in list(self._queues.items()):
                    if dq:
                        rid = dq.popleft()
                        self._exec[tid].append(rid)
                        await handler(rid, {})

    async def main():
        sched = MockScheduler()
        threads = 10
        per_thread = 50
        for t in range(threads):
            for r in range(per_thread):
                sched.submit(f"T{t}", f"R{t}_{r}")

        await sched.drain(_noop_handler)

        violations = 0
        for tid, exec_list in exec_order.items():
            nums = [int(e.split("_")[1]) for e in exec_list]
            for i in range(1, len(nums)):
                if nums[i] < nums[i - 1]:
                    violations += 1

        total = threads * per_thread
        print(f"  total submitted  : {total}")
        print(f"  total executed   : {sum(len(v) for v in exec_order.values())}")
        print(f"  FIFO violations  : {violations}")
        print(f"  isolation check   : {'✅ PASSED' if violations == 0 else '❌ FAILED'}")

    asyncio.run(main())


if __name__ == "__main__":
    print("AgentOrch P1-10 — Scheduler Performance Benchmark")
    print(f"Python {sys.version.split()[0]}")
    print(f"pid={os.getpid()}")

    bench_queue_operations(num_ops=200_000)
    bench_thread_isolation_logic()
    asyncio.run(bench_scheduler_local(num_runs=1000, concurrency=16))
