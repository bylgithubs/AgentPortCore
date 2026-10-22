from __future__ import annotations

import json
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "src"))

from agentportcore.engine.infrastructure.checkpoint import DeltaCheckpointStore, diff_states, patch_state

_STATIC_LEVELS: dict | None = None


def _get_static_levels(depth: int = 4, list_items: int = 20) -> dict:
    global _STATIC_LEVELS
    if _STATIC_LEVELS is not None:
        return _STATIC_LEVELS
    levels = {}
    for i in range(depth):
        level = {}
        for j in range(list_items):
            level[f"item_{j}"] = f"static_{i}_{j}_{'x' * 50}"
        levels[f"level_{i}"] = level
    _STATIC_LEVELS = levels
    return levels


def gen_state(step: int, depth: int = 4, list_items: int = 20) -> dict:
    state = {"step": step, "timestamp": 0}
    state.update(_get_static_levels(depth, list_items))
    state["messages"] = [
        {"role": "user" if k % 2 == 0 else "assistant", "content": f"msg_{k}_{'y' * 200}"}
        for k in range(min(step + 1, 50))
    ]
    return state


def bench_diff_patch(iterations: int = 200):
    print(f"\n{'=' * 60}")
    print(f"BENCH: diff_states + patch_state (iterations={iterations})")
    print(f"{'=' * 60}")

    old = gen_state(0)
    times = []
    for i in range(1, iterations + 1):
        new = gen_state(i)
        t0 = time.perf_counter()
        delta = diff_states(old, new)
        restored = patch_state(old, delta)
        t1 = time.perf_counter()
        assert restored == new
        old = new
        times.append((t1 - t0) * 1000)

    print(f"  mean : {statistics.mean(times):.3f} ms")
    print(f"  p50  : {statistics.median(times):.3f} ms")
    print(f"  p95  : {sorted(times)[int(len(times) * 0.95)]:.3f} ms")
    print(f"  p99  : {sorted(times)[int(len(times) * 0.99)]:.3f} ms")
    print(f"  max  : {max(times):.3f} ms")
    return statistics.mean(times)


def bench_storage_savings(num_checkpoints: int = 100):
    print(f"\n{'=' * 60}")
    print(f"BENCH: Storage savings — Delta vs Full (checkpoints={num_checkpoints})")
    print(f"{'=' * 60}")

    store = DeltaCheckpointStore(max_deltas_per_thread=500)

    full_total = 0
    delta_total = 0
    baseline_size = 0

    for i in range(num_checkpoints):
        state = gen_state(i)
        state_json = json.dumps(state, default=str)
        full_total += len(state_json.encode("utf-8"))
        if i == 0:
            baseline_size = len(state_json.encode("utf-8"))
            store.save("bench_thread", f"cp_{i}", state, full=True)
            delta_total += len(state_json.encode("utf-8"))
        else:
            prior = store._replay_to("bench_thread", f"cp_{i - 1}")
            delta = diff_states(prior, state)
            delta_json = json.dumps(delta, default=str)
            delta_total += len(delta_json.encode("utf-8"))
            store.save("bench_thread", f"cp_{i}", state)

    print(f"  checkpoint count    : {num_checkpoints}")
    print(f"  baseline state size  : {baseline_size:,} bytes ({baseline_size / 1024:.1f} KB)")
    print(f"  FULL total (cumul.) : {full_total:,} bytes ({full_total / 1024 / 1024:.2f} MB)")
    print(f"  DELTA total         : {delta_total:,} bytes ({delta_total / 1024:.1f} KB)")
    print(f"  savings             : {(1 - delta_total / full_total) * 100:.1f}%")
    print(f"  compression ratio   : {full_total / max(delta_total, 1):.1f}x")
    print(f"  store.total_deltas  : {store.total_deltas()}")
    print(f"  store.estimated_size: {store.estimated_size_bytes():,} bytes")

    # 验证恢复正确性
    restored = store.load("bench_thread", f"cp_{num_checkpoints - 1}")
    expected = gen_state(num_checkpoints - 1)
    assert restored == expected, "Recovery mismatch!"
    print("  recovery check      : ✅ passed")

    return {"full": full_total, "delta": delta_total, "ratio": full_total / max(delta_total, 1)}


def bench_replay_latency(num_checkpoints: int = 200):
    print(f"\n{'=' * 60}")
    print(f"BENCH: Recovery latency — replay delta chain (checkpoints={num_checkpoints})")
    print(f"{'=' * 60}")

    store = DeltaCheckpointStore(max_deltas_per_thread=500)
    states = []
    for i in range(num_checkpoints):
        state = gen_state(i)
        states.append(state)
        store.save("bench_replay", f"cp_{i}", state)

    # 随机恢复点
    targets = [int(num_checkpoints * p) for p in (0.25, 0.5, 0.75, 1.0)]
    times = []
    for t_idx in targets:
        cp_id = f"cp_{t_idx - 1}"
        t0 = time.perf_counter()
        restored = store.load("bench_replay", cp_id)
        t1 = time.perf_counter()
        assert restored == states[t_idx - 1]
        ms = (t1 - t0) * 1000
        times.append(ms)
        print(f"  recover to cp_{t_idx - 1} ({t_idx} deltas back): {ms:.3f} ms")

    print(f"  avg : {statistics.mean(times):.3f} ms")
    return statistics.mean(times)


def bench_compaction(max_deltas: int = 100, compact_threshold: int = 30):
    print(f"\n{'=' * 60}")
    print(f"BENCH: Compaction (max={max_deltas}, threshold={compact_threshold})")
    print(f"{'=' * 60}")

    store = DeltaCheckpointStore(max_deltas_per_thread=max_deltas, compact_threshold=compact_threshold)
    for i in range(max_deltas + 20):
        state = gen_state(i)
        store.save("bench_compact", f"cp_{i}", state)

    print(f"  deltas before compaction : {store.total_deltas()}")
    print(f"  estimated size before    : {store.estimated_size_bytes():,} bytes")

    # 强制 compaction
    store._compact("bench_compact")
    print(f"  deltas after compaction  : {store.total_deltas()}")
    print(f"  estimated size after     : {store.estimated_size_bytes():,} bytes")

    # 验证恢复仍正确
    last_cp = f"cp_{max_deltas + 19}"
    restored = store.load("bench_compact", last_cp)
    expected = gen_state(max_deltas + 19)
    assert restored == expected
    print("  recovery check after compact : ✅ passed")


if __name__ == "__main__":
    print("AgentOrch P1-10 — Delta Checkpoint Performance Benchmark")
    print(f"Python {sys.version.split()[0]}")
    print(f"pid={os.getpid()}")

    bench_diff_patch(iterations=500)
    stats = bench_storage_savings(num_checkpoints=200)
    bench_replay_latency(num_checkpoints=300)
    bench_compaction(max_deltas=150, compact_threshold=40)

    print(f"\n{'=' * 60}")
    print("SUMMARY")
    print(f"{'=' * 60}")
    print(f"  Storage compression : {stats['ratio']:.1f}x (savings {(1 - 1 / stats['ratio']) * 100:.1f}%)")
    print()
