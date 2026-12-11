"""L3 人工标注闭环（HITL）命令行入口。

子命令：
  status        查看标注队列概况（PENDING / COMPLETED、最近入队样本）
  reflow        拉取已完成标注，回写本地 jsonl metadata.hitl（人工分值）
  enqueue-report  从 latest-gate.json 的失败样本补入队（解析 trace_url 拿 trace_id）

用法：
  python eval/scripts/sync_hitl.py status
  python eval/scripts/sync_hitl.py reflow
  python eval/scripts/sync_hitl.py enqueue-report --report eval/reports/latest-gate.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dotenv import load_dotenv

load_dotenv()

from eval import EVAL_ROOT
from eval.hitl import (
    enqueue_traces,
    get_queue,
    list_items,
    record_enqueued,
    reflow,
    resolve_queue_id,
)
from eval.scripts.run_experiment import CONFIG_PATH, load_config

REPORT_PATH = os.path.join(EVAL_ROOT, "reports", "latest-gate.json")


def cmd_status(config: dict[str, Any]) -> int:
    hitl = config.get("hitl") or {}
    qname = hitl.get("queue_name", "AgentPortCore")
    qid = resolve_queue_id(qname)
    if not qid:
        print(f"[hitl] queue '{qname}' not found")
        return 1
    queue = get_queue(qid) or {}
    items = list_items(qid)
    pending = [i for i in items if i.get("status") == "PENDING"]
    completed = [i for i in items if i.get("status") == "COMPLETED"]
    print(f"queue: {qname}  id={qid}")
    print(f"  scoreConfigIds: {queue.get('score_config_ids')}")
    print(f"  total items: {len(items)}  pending: {len(pending)}  completed: {len(completed)}")
    if pending:
        print("  recent pending (first 10):")
        for it in pending[:10]:
            print(f"    - {it.get('object_id')}  created={it.get('created_at')}")
    return 0


def _trace_id_from_url(url: str | None) -> str | None:
    if not url:
        return None
    return url.rstrip("/").split("/")[-1] or None


def cmd_enqueue_report(config: dict[str, Any], report_path: str) -> int:
    if not os.path.exists(report_path):
        print(f"[hitl] report not found: {report_path}", file=sys.stderr)
        return 1
    with open(report_path, encoding="utf-8") as f:
        report = json.load(f)
    failures = report.get("failures") or []
    candidates = []
    seen: set[str] = set()
    for fl in failures:
        tid = _trace_id_from_url(fl.get("trace_url"))
        if not tid or tid in seen:
            continue
        seen.add(tid)
        candidates.append({
            "trace_id": tid,
            "sample_id": fl.get("sample_id"),
            "layer": fl.get("layer"),
            "score": fl.get("score"),
            "reason": "gate_failure_report",
            "experiment_url": report.get("experiment_url"),
            "enqueued_at": report.get("generated_at"),
        })
    if not candidates:
        print("[hitl] no failed samples with trace_url in report; nothing to enqueue")
        return 0

    hitl = config.get("hitl") or {}
    qid = resolve_queue_id(hitl.get("queue_name", "AgentPortCore"))
    if not qid:
        print("[hitl] queue not found", file=sys.stderr)
        return 1
    res = enqueue_traces(qid, [c["trace_id"] for c in candidates])
    record_enqueued(config, candidates, report.get("dataset_path") or os.path.join(EVAL_ROOT, "datasets"))
    print(f"[hitl] enqueued {len(res['enqueued'])} (skipped {len(res['skipped'])}) from report failures")
    if res["errors"]:
        print(f"[hitl] errors: {len(res['errors'])}")
        for e in res["errors"][:5]:
            print(f"    {e}")
    return 0


def cmd_reflow(config: dict[str, Any]) -> int:
    stats = reflow(config)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    if stats.get("error"):
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L3 HITL: enqueue low-score samples + reflow human annotations")
    parser.add_argument("command", choices=["status", "reflow", "enqueue-report"])
    parser.add_argument("--config", default=CONFIG_PATH)
    parser.add_argument("--report", default=REPORT_PATH)
    args = parser.parse_args(argv)
    config = load_config(args.config)
    if args.command == "status":
        return cmd_status(config)
    if args.command == "reflow":
        return cmd_reflow(config)
    return cmd_enqueue_report(config, args.report)


if __name__ == "__main__":
    raise SystemExit(main())