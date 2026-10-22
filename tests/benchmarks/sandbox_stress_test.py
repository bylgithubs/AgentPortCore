"""Sandbox 并发与压力测试 — 不是 pytest，是基准脚本。

运行方式:
    python tests/benchmarks/sandbox_stress_test.py

测试维度:
  1. 多用户并发 acquire/execute/destroy
  2. 高频命令执行吞吐
  3. 大量文件读写 (写 100 个 10KB 文件 + 递归 list + read + delete)
  4. 自动清理后台任务 + idle 回收
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "src"))

CONCURRENCY = 20
COMMANDS_PER_SESSION = 30
FILE_COUNT = 100
FILE_SIZE_KB = 10


async def run_concurrent_sessions():
    """并发创建 CONCURRENCY 个 session，每个执行 COMMANDS_PER_SESSION 条命令。"""
    from agentportcore.engine.infrastructure.sandbox.manager import SandboxManager

    mgr = SandboxManager(auto_cleanup=False)

    async def worker(i: int):
        sess = await mgr.acquire(uid=f"stress-{i}", thread_id=f"t-{i}")
        sid = sess.session_id
        t0 = time.perf_counter()
        for j in range(COMMANDS_PER_SESSION):
            await mgr.execute(sid, f"echo hello_{i}_{j} >> log.txt", timeout=30)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        await mgr.destroy(sid)
        return elapsed_ms

    print(f"[并发测试] {CONCURRENCY} 会话 x {COMMANDS_PER_SESSION} 命令...")
    t0 = time.perf_counter()
    results = await asyncio.gather(*[worker(i) for i in range(CONCURRENCY)])
    total_s = time.perf_counter() - t0

    per_cmd_ms = [r / COMMANDS_PER_SESSION for r in results]
    cmd_count = CONCURRENCY * COMMANDS_PER_SESSION
    print(f"  总命令: {cmd_count}")
    print(f"  总耗时: {total_s:.2f}s  吞吐量: {cmd_count / total_s:.0f} cmd/s")
    print(
        f"  单命令: min={min(per_cmd_ms):.1f}ms  p50={sorted(per_cmd_ms)[CONCURRENCY // 2]:.1f}ms  max={max(per_cmd_ms):.1f}ms"
    )
    print(f"  session 数存活: {len(mgr.list_sessions())}")
    return total_s


async def run_file_stress():
    """大量文件写入 + 列出 + 读取 + 删除。"""
    from agentportcore.engine.infrastructure.sandbox.manager import SandboxManager

    mgr = SandboxManager(auto_cleanup=False)
    sess = await mgr.acquire(uid="file-stress", thread_id="t1")
    sid = sess.session_id

    print(f"[文件压力] 写入 {FILE_COUNT} 个 {FILE_SIZE_KB}KB 文件...")
    t0 = time.perf_counter()
    for i in range(FILE_COUNT):
        data = b"x" * (FILE_SIZE_KB * 1024)
        mgr.write_session_file(sid, f"bulk_{i:03d}.bin", data)
    write_s = time.perf_counter() - t0
    print(f"  写入: {write_s:.2f}s ({FILE_COUNT / write_s:.0f} files/s)")

    t0 = time.perf_counter()
    files = mgr.list_session_files(sid, ".", recursive=True)
    list_s = time.perf_counter() - t0
    print(f"  list: {list_s:.3f}s  文件数: {len(files)}")

    t0 = time.perf_counter()
    for i in range(FILE_COUNT):
        mgr.read_session_file(sid, f"bulk_{i:03d}.bin", as_bytes=True)
    read_s = time.perf_counter() - t0
    print(f"  读完: {read_s:.2f}s ({FILE_COUNT / read_s:.0f} files/s)")

    t0 = time.perf_counter()
    for i in range(FILE_COUNT):
        mgr.delete_session_file(sid, f"bulk_{i:03d}.bin")
    del_s = time.perf_counter() - t0
    print(f"  删除: {del_s:.2f}s ({FILE_COUNT / del_s:.0f} files/s)")

    status = mgr.get_session_status(sid)
    print(f"  最终磁盘: {status['disk_usage_bytes']}B  命令数: {status['command_count']}")

    await mgr.destroy(sid)


async def run_cleanup_loop_stress():
    """GC loop 在压力下能正确回收 idle session。"""
    from agentportcore.engine.infrastructure.sandbox.manager import SandboxManager

    mgr = SandboxManager(auto_cleanup=False, idle_timeout_seconds=1, gc_interval_seconds=1, start_cleanup_loop=True)
    sessions = []
    for i in range(5):
        sess = await mgr.acquire(uid=f"gc-{i}", thread_id=f"t{i}")
        sessions.append(sess.session_id)
    print(f"[GC 压力] 创建了 {len(sessions)} 个 idle session，等待 GC 回收...")
    await asyncio.sleep(3)
    remaining = len(mgr.list_sessions())
    print(f"  回收后剩余: {remaining}  (预期 0)")
    assert remaining == 0, f"GC 未完全回收，剩余 {remaining}"
    await mgr.stop_cleanup_loop()


async def main():
    print("=" * 60)
    print("AgentOrch Sandbox Stress Test")
    print("=" * 60)

    try:
        await run_concurrent_sessions()
    except Exception as exc:
        print(f"[并发测试] FAILED: {exc}")

    try:
        await run_file_stress()
    except Exception as exc:
        print(f"[文件压力] FAILED: {exc}")

    try:
        await run_cleanup_loop_stress()
    except Exception as exc:
        print(f"[GC 压力] FAILED: {exc}")

    print("\n全部压力测试完成")


if __name__ == "__main__":
    asyncio.run(main())
