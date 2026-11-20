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
        expected={"final_output": out, "acceptance": dims, "run_status": str(getattr(run, "status", ""))},
        criteria=["criterion:output_quality", "criterion:instruction_following"],
        threshold=0.7,
        metadata={
            "source": "production",
            "complexity": complexity,
            "run_id": str(getattr(run, "id", "")),
            "origin": "real",
        },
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
