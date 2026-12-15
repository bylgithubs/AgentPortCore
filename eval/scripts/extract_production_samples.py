"""生产流量回放样本抽取管道（实施方案 5.1）。

从 PostgreSQL RunRepository 按 thread_id 抽取真实 run（query + 轨迹 + 输出 + 状态），
脱敏后追加进 ``eval/datasets/l2/production/production_real.jsonl``。

默认零外部依赖：未提供 --threads / EVAL_PRODUCTION_THREADS 或 PG 不可用时优雅跳过，
不产出也不报错（L2 基线样本由 gen_l2_samples.py 保证）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

from eval import EVAL_ROOT
from eval.datasets.schema import EvalSample, write_jsonl

L2_PROD_DIR = os.path.join(EVAL_ROOT, "datasets", "l2", "production")
REAL_FILE = os.path.join(L2_PROD_DIR, "production_real.jsonl")

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_TOKEN_RE = re.compile(r"\b(?:sk|pk|ghp|gho|xox[baprs]|AIza)[A-Za-z0-9_\-]{12,}\b")
_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def _redact(text: object) -> str:
    value = str(text or "")
    value = _EMAIL_RE.sub("[REDACTED_EMAIL]", value)
    value = _TOKEN_RE.sub("[REDACTED_TOKEN]", value)
    value = _IP_RE.sub("[REDACTED_IP]", value)
    return value


def _read_existing_ids(path: str) -> set[str]:
    if not os.path.exists(path):
        return set()
    ids: set[str] = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                ids.add(json.loads(line)["sample_id"])
            except (json.JSONDecodeError, KeyError):
                continue
    return ids


def _read_existing(path: str) -> dict[str, EvalSample]:
    out: dict[str, EvalSample] = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                s = EvalSample.from_json_line(line)
                out[s.sample_id] = s
            except (json.JSONDecodeError, KeyError):
                continue
    return out


def _run_latency_ms(run: object) -> int | None:
    """从 run 记录推断端到端耗时（毫秒）；取不到返回 None。

    追踪-评测一体化：生产样本携带真实 latency_ms，使离线门禁的 latency 阈值
    判定（gate_config.max_latency_p95_ms）在有数据时生效，无数据时显式跳过。
    """
    for field in ("duration_ms", "latency_ms", "total_latency_ms"):
        val = getattr(run, field, None)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
    start = getattr(run, "started_at", None) or getattr(run, "created_at", None)
    end = getattr(run, "finished_at", None) or getattr(run, "completed_at", None)
    if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end > start:
        return int((end - start) * 1000)
    return None


def _run_tokens_used(run: object) -> int | None:
    """从 run.token_usage 聚合总 token 用量；取不到返回 None。

    追踪-评测一体化：生产样本携带真实 tokens_used，使离线门禁的 token_cost
    统计与阈值判定（gate_config.max_tokens_avg）在有数据时生效，无数据时跳过。
    兼容多种回填口径：优先 total_tokens / total_token_usage，否则 prompt+completion。
    """
    usage = getattr(run, "token_usage", None)
    if not isinstance(usage, dict) or not usage:
        return None
    for key in ("total_tokens", "total_token_usage", "tokens"):
        val = usage.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    if isinstance(prompt, (int, float)) and isinstance(completion, (int, float)):
        total = int(prompt) + int(completion)
        if total > 0:
            return total
    return None


def _run_to_sample(run: object, existing: set[str]) -> EvalSample | None:
    run_id = str(getattr(run, "id", "") or "")
    if not run_id:
        return None
    sid = f"prod-real-{run_id}"
    if sid in existing:
        return None
    payload = getattr(run, "input_payload", None) or {}
    query = _redact(payload.get("query") or payload.get("message") or getattr(run, "output_preview", "") or "")
    if not query.strip():
        return None
    complexity_raw = getattr(run, "complexity_level", "L2")
    complexity = str(getattr(complexity_raw, "value", complexity_raw)).split("_")[0]
    out = _redact(getattr(run, "output_preview", "") or "completed the request")
    dims = ["complex_problem"]
    metadata: dict[str, object] = {
        "source": "production",
        "complexity": complexity,
        "run_id": run_id,
        # 业务约定 trace_id == run_id（见 observability.trace_view_links），
        # 显式写入使样本可被追踪体系定位、HITL 入队关联原始生产 trace。
        "trace_id": run_id,
        "origin": "real",
    }
    latency_ms = _run_latency_ms(run)
    if latency_ms is not None:
        metadata["latency_ms"] = latency_ms
    tokens_used = _run_tokens_used(run)
    if tokens_used is not None:
        metadata["tokens_used"] = tokens_used
    return EvalSample(
        sample_id=sid,
        level="l2",
        tags=[
            f"complexity:{complexity}",
            "source:production",
            "suite:llm_judge",
            "origin:real",
            *[f"dimension:{d}" for d in dims],
        ],
        query=query,
        input_payload={"complexity": complexity, "thread_id": getattr(run, "conversation_thread_id", None)},
        expected={"final_output": out, "acceptance": dims, "run_status": str(getattr(run, "status", "")), "trace_id": run_id},
        criteria=["criterion:output_quality", "criterion:instruction_following"],
        threshold=0.7,
        metadata=metadata,
    )


async def _extract(threads: list[str]) -> list[EvalSample]:
    from agentportcore.engine.infrastructure.postgres.run_repository import PostgresRunRepository

    repo = PostgresRunRepository()
    existing = _read_existing_ids(REAL_FILE)
    out: list[EvalSample] = []
    for tid in threads:
        try:
            runs = await repo.list_by_thread(tid)
        except Exception as e:
            print(f"[extract_production] list_by_thread({tid}) failed: {type(e).__name__}: {e}")
            continue
        for r in runs:
            s = _run_to_sample(r, existing)
            if s is not None:
                existing.add(s.sample_id)
                out.append(s)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract real production runs into L2 eval dataset")
    parser.add_argument("--threads", default=os.environ.get("EVAL_PRODUCTION_THREADS", ""))
    args = parser.parse_args()
    threads = [t.strip() for t in args.threads.split(",") if t.strip()]
    if not threads:
        print("[extract_production] no thread ids (set --threads or EVAL_PRODUCTION_THREADS); skipping real extraction")
        return 0
    os.makedirs(L2_PROD_DIR, exist_ok=True)
    samples = asyncio.run(_extract(threads))
    if not samples:
        print("[extract_production] no new production samples extracted")
        return 0
    merged = _read_existing(REAL_FILE)
    for s in samples:
        merged[s.sample_id] = s
    write_jsonl(list(merged.values()), REAL_FILE)
    print(f"[extract_production] wrote {len(merged)} real production samples -> {REAL_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())