"""locust 容量门禁 CLI（实施方案 §3.2 / §6 Phase 3）。

在受控评测环境对 SUT 做并发压测，消费 locust 导出的统计结果判定容量是否
达标（p95 / 失败率 / 最小请求数）。默认仅输出参考结论、不阻塞（对齐 §7
风险回退约定 + 压测依赖运行中的 SUT，CI 无服务时优雅跳过）；``--block``
时存在真实 breach 才退出码非 0，可接入 nightly/weekly 门禁。

用法：
  uv run python eval/scripts/capacity_gate.py                                    # 默认 10 用户 / 20s 冒烟
  uv run python eval/scripts/capacity_gate.py --target http://127.0.0.1:8000 --users 20 --run-time 30s
  uv run python eval/scripts/capacity_gate.py --block --p95-max-ms 800 --failure-rate-max 0.005
  EVAL_CAPACITY_PATH=/runs EVAL_CAPACITY_METHOD=POST \\
    EVAL_CAPACITY_PAYLOAD='{"message":"smoke"}' uv run python eval/scripts/capacity_gate.py
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import tempfile
from typing import Any
from urllib import error, request

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

from agentportcore.evaluation import langfuse_client
from agentportcore.evaluation.langfuse_client import emit_dimension_score
from agentportcore.evaluation.metrics.adapters.base import LatencyAdapter
from agentportcore.evaluation.metrics.capacity import (
    CapacityStats,
    CapacityThresholds,
    evaluate_capacity,
    parse_locust_stats_row,
)
from agentportcore.evaluation.pipeline import EvaluationPipeline, PipelineHooks

from eval import EVAL_ROOT

LOCUSTFILE = os.path.join(EVAL_ROOT, "locust", "locustfile.py")
DEFAULT_TARGET = os.environ.get("EVAL_CAPACITY_TARGET", "http://127.0.0.1:8000")


def _probe(target: str, timeout: float = 3.0) -> bool:
    url = target.rstrip("/") + "/health/live"
    try:
        with request.urlopen(url, timeout=timeout) as resp:
            return 200 <= resp.status < 500
    except (error.URLError, OSError, TimeoutError):
        return False


def _read_aggregated_row(csv_path: str) -> dict[str, Any] | None:
    if not os.path.exists(csv_path):
        return None
    with open(csv_path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            name = (row.get("Name") or "").strip()
            typ = (row.get("Type") or "").strip()
            if name == "Aggregated" or typ == "Aggregated":
                return row
    return None


def _print(result, target: str, users: int, run_time: str) -> None:
    print("=" * 64)
    print("  Capacity Gate (locust)")
    print("=" * 64)
    print(f"  target   : {target}")
    print(f"  users    : {users}   run_time: {run_time}")
    st = result.stats
    print(f"  requests : {st.get('requests')}   failures: {st.get('failures')}   rps: {st.get('rps')}")
    print(
        f"  latency  : avg={st.get('avg_ms')}ms  p50={st.get('p50_ms')}ms  p95={st.get('p95_ms')}ms  p99={st.get('p99_ms')}ms"
    )
    print(f"  failure_rate: {st.get('failure_rate')}")
    th = result.thresholds
    print(
        f"  threshold: p95<={th.get('p95_max_ms')}ms  failure_rate<={th.get('failure_rate_max')}  min_requests>={th.get('min_requests')}"
    )
    print("-" * 64)
    if result.skipped:
        print(f"  SKIPPED: {result.reason}")
    elif result.passed:
        print("  PASSED (capacity within thresholds)")
    else:
        print("  BREACH:")
        for b in result.breaches:
            print(f"    - {b}")
    print(f"  blocking = {result.blocking}")
    print("=" * 64)


def _emit_capacity_scores(stats: CapacityStats, thresholds: CapacityThresholds, target: str) -> None:
    """把 locust 聚合指标归一化为能力维度分，best-effort 发射到 Langfuse（A1 单一落库点）。

    当前接通 ``latency`` 维（p95 vs 阈值）；Langfuse 未配置或发射失败时静默 no-op，
    绝不影响门禁判定与退出码。后续可扩展 token_cost / SLO 等 adapter 维。
    """
    try:
        host = target.rstrip("/").split("://")[-1].split("/")[0] or "unknown"
        run_id = f"eval-capacity:{host}"
        if stats.p95_ms and stats.p95_ms > 0:
            result = LatencyAdapter(slug="latency").measure(
                {"p95": float(stats.p95_ms), "threshold_ms": float(thresholds.p95_max_ms)}
            )
            failure_rate = round(stats.failures / stats.requests, 6) if stats.requests else 0.0
            emit_dimension_score(
                run_id,
                "latency",
                float(result.score),
                level="capacity",
                extra_metadata={
                    "source": "locust",
                    "p95_ms": stats.p95_ms,
                    "p50_ms": stats.p50_ms,
                    "p99_ms": stats.p99_ms,
                    "threshold_ms": thresholds.p95_max_ms,
                    "requests": stats.requests,
                    "failure_rate": failure_rate,
                },
            )
        langfuse_client.flush()
    except Exception as exc:  # noqa: BLE001
        print(f"[capacity] langfuse emit skipped: {exc}", file=sys.stderr)


def _capacity_runner(*, stats, thresholds=None, block=False, target=None):
    """L2 算分 + A1 落库的统一 runner，经 pipeline.run_capacity 调度。

    仅当 stats 为真实压测结果（CapacityStats）时才发射维度分；skipped 路径
    （probe 失败 / 无聚合行）传空 dict，不发射，行为与原直连实现等价。
    """
    result = evaluate_capacity(stats, thresholds, block_on_breach=block)
    if isinstance(stats, CapacityStats):
        _emit_capacity_scores(stats, thresholds or CapacityThresholds(), target or DEFAULT_TARGET)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run locust capacity smoke and judge against thresholds")
    parser.add_argument(
        "--target",
        default=DEFAULT_TARGET,
        help="SUT base url (default: $EVAL_CAPACITY_TARGET or http://127.0.0.1:8000)",
    )
    parser.add_argument("--users", type=int, default=10, help="concurrent users (default 10)")
    parser.add_argument("--spawn-rate", type=float, default=5, help="users spawned per second (default 5)")
    parser.add_argument("--run-time", default="20s", help="locust run time e.g. 20s / 1m (default 20s)")
    parser.add_argument("--locustfile", default=LOCUSTFILE)
    parser.add_argument("--p95-max-ms", type=float, default=1000.0)
    parser.add_argument("--failure-rate-max", type=float, default=0.01)
    parser.add_argument("--min-requests", type=int, default=1)
    parser.add_argument("--probe-timeout", type=float, default=3.0)
    parser.add_argument("--block", action="store_true", help="exit non-zero on breach (default: reference only)")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args(argv)
    pipeline = EvaluationPipeline(hooks=PipelineHooks(capacity_runner=_capacity_runner))

    if not _probe(args.target, timeout=args.probe_timeout):
        result = pipeline.run_capacity(
            stats={},
            thresholds=CapacityThresholds(
                p95_max_ms=args.p95_max_ms, failure_rate_max=args.failure_rate_max, min_requests=args.min_requests
            ),
        )
        result.skipped = True
        result.reason = f"target unreachable: {args.target}/health/live"
        result.stats = {"requests": 0}
        if args.json:
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        else:
            _print(result, args.target, args.users, args.run_time)
        return 0

    with tempfile.TemporaryDirectory(prefix="eval-capacity-") as tmp:
        prefix = os.path.join(tmp, "run")
        cmd = [
            "uv",
            "run",
            "locust",
            "-f",
            args.locustfile,
            "--headless",
            "--users",
            str(args.users),
            "--spawn-rate",
            str(args.spawn_rate),
            "--run-time",
            args.run_time,
            "--host",
            args.target,
            "--csv",
            prefix,
            "--loglevel",
            "WARNING",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, cwd=PROJECT_ROOT, timeout=300)
        except FileNotFoundError:
            print("[capacity] locust not available; run `uv add locust` in evaluation workspace", file=sys.stderr)
            return 0
        except subprocess.TimeoutExpired:
            print("[capacity] locust run timed out", file=sys.stderr)
            return 0
        if proc.returncode != 0:
            print(f"[capacity] locust exited {proc.returncode}:\n{proc.stderr[-2000:]}", file=sys.stderr)

        row = _read_aggregated_row(prefix + "_stats.csv")
        if row is None:
            result = pipeline.run_capacity(stats={})
            result.skipped = True
            result.reason = "no aggregated stats produced by locust"
            result.stats = {"requests": 0}
            if args.json:
                print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
            else:
                _print(result, args.target, args.users, args.run_time)
            return 0

    stats = parse_locust_stats_row(row)
    thresholds = CapacityThresholds(
        p95_max_ms=args.p95_max_ms,
        failure_rate_max=args.failure_rate_max,
        min_requests=args.min_requests,
    )
    result = pipeline.run_capacity(stats=stats, thresholds=thresholds, block=args.block, target=args.target)

    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print(result, args.target, args.users, args.run_time)

    return 1 if result.blocking else 0


if __name__ == "__main__":
    raise SystemExit(main())