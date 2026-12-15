"""L3 人工标注闭环（HITL）：低分样本入队 + 人工结果回流。

通过 Langfuse v5 SDK（兼容 v4.88 服务端）操作 Annotation Queue：
  * 入队：annotation_queues.create_queue_item（objectType=TRACE）
  * 列项：annotation_queues.list_queue_items（自动翻页，PENDING/COMPLETED）
  * 人工分值：scores.get_many(trace_id=..., queue_id=...)  取队列内人工分
  * 队列详情：annotation_queues.get_queue（含 score_config_ids）

底层封装统一在 agentportcore.evaluation.langfuse_client（best-effort 降级），
本模块不直接发 HTTP，避免重复维护 v3/v2 路径差异。

门禁决策永远以本地离线先算为准，本模块仅做「样本送入队列」与「标注结果回写」，
不参与 PASS/BLOCK 判定；任何异常都不影响门禁（软流程）。
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from agentportcore.evaluation import langfuse_client
from eval import EVAL_ROOT


# ── 队列解析与列项 ──────────────────────────────────────────────────────────


def resolve_queue_id(name: str) -> str | None:
    """按队列名解析 id，未配置/不存在返回 None（best-effort）。"""
    return langfuse_client.find_annotation_queue_id(name)


def get_queue(qid: str) -> dict[str, Any] | None:
    return langfuse_client.get_annotation_queue(qid)


def list_items(qid: str, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    return langfuse_client.list_annotation_items(qid, status=status, limit=limit)


# ── 入队（幂等） ────────────────────────────────────────────────────────────


def enqueue_traces(qid: str, trace_ids: list[str]) -> dict[str, Any]:
    """把 trace_id 列表推入标注队列，已存在的 object_id 自动跳过（幂等）。

    入参为业务 trace_id / run_id；Langfuse 侧 object_id 统一归一为 32-hex
    （``enqueue_annotation`` 内部转换），查重与去重集合均按 hex 比较，避免同一
    业务 trace 因原始 / hex 形态不同被重复入队。
    """
    existing = {it.get("object_id") for it in list_items(qid) if it.get("object_id")}
    enqueued: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []
    for tid in trace_ids:
        if not tid:
            skipped.append(tid)
            continue
        oid = langfuse_client.normalize_trace_object_id(tid)
        if oid in existing:
            skipped.append(tid)
            continue
        if langfuse_client.enqueue_annotation(qid, tid):
            enqueued.append(tid)
            existing.add(oid)
        else:
            errors.append(f"{tid}: enqueue failed (langfuse best-effort)")
    return {"enqueued": enqueued, "skipped": skipped, "errors": errors}


# ── 候选提取：从 v4 result 找应入队样本 ─────────────────────────────────────


def _meta_of(ir: Any) -> dict[str, Any]:
    item = getattr(ir, "item", None) or {}
    if isinstance(item, dict):
        return (item.get("metadata") or {})
    return {}


def _sample_id_of(ir: Any) -> str:
    item = getattr(ir, "item", None) or {}
    if isinstance(item, dict):
        meta = item.get("metadata") or {}
        return str(item.get("sample_id") or meta.get("sample_id") or "")
    return ""


def collect_candidates(result: Any, config: dict[str, Any]) -> list[dict[str, Any]]:
    """从 v4 run_experiment 结果提取应入队样本：L2 低分 / 命中高风险标签。"""
    hitl = config.get("hitl") or {}
    if not hitl.get("enabled", True):
        return []
    l2_below = float(hitl.get("enqueue_on_l2_below", 0.8))
    risk_tags = set(hitl.get("enqueue_high_risk_tags") or [])
    max_n = int(hitl.get("max_enqueue_per_run", 50))

    out: list[dict[str, Any]] = []
    for ir in getattr(result, "item_results", []) or []:
        tid = getattr(ir, "trace_id", None)
        sid = _sample_id_of(ir)
        if not tid or not sid:
            continue
        meta = _meta_of(ir)
        level = str(meta.get("level") or "")
        tags = set(meta.get("tags") or [])
        reason: str | None = None
        score: float | None = None

        if tags & risk_tags:
            reason = "high_risk_tag"
        if level == "l2":
            for ev in getattr(ir, "evaluations", []) or []:
                if getattr(ev, "name", None) == "l2_judge":
                    val = getattr(ev, "value", None)
                    if isinstance(val, (int, float)):
                        score = float(val)
                        if score < l2_below:
                            reason = reason or f"l2_low({score:.3f}<{l2_below})"
                    break
        if not reason:
            continue
        out.append({
            "trace_id": tid, "sample_id": sid, "layer": level.upper() or "L?",
            "score": score, "reason": reason,
            "experiment_url": getattr(result, "experiment_url", None),
            "enqueued_at": time.time(),
        })
        if len(out) >= max_n:
            break
    return out


# ── state：trace_id → 样本映射（回流定位 jsonl 用） ─────────────────────────


def _state_path(config: dict[str, Any]) -> str:
    p = (config.get("hitl") or {}).get("state_file") or "eval/reports/hitl-trace-state.json"
    return p if os.path.isabs(p) else os.path.join(EVAL_ROOT, os.path.relpath(p, "eval"))


def load_state(config: dict[str, Any]) -> dict[str, Any]:
    path = _state_path(config)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(config: dict[str, Any], state: dict[str, Any]) -> None:
    path = _state_path(config)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)


def record_enqueued(config: dict[str, Any], candidates: list[dict[str, Any]],
                    dataset_path: str) -> int:
    state = load_state(config)
    n = 0
    for c in candidates:
        tid = c["trace_id"]
        oid = langfuse_client.normalize_trace_object_id(tid)
        prev = state.get(oid) or {}
        state[oid] = {**prev, **c, "trace_id": tid, "langfuse_object_id": oid,
                      "dataset_path": dataset_path}
        n += 1
    save_state(config, state)
    return n


# ── 回流：拉取已完成标注 → 队列内人工分 → 回写 jsonl ──────────────────────


def _fetch_human_score(trace_id: str, queue_id: str | None) -> dict[str, Any] | None:
    """取某 trace 在指定标注队列内的最新人工分值（queue_id 过滤确保只取人工分）。

    启用 enrich：v4.88 公共 score 列表不返回 comment/config_id，经 ClickHouse 回填，
    让 reflow 能取回人工评审的文字理由沉淀到 metadata.hitl。
    """
    scores = langfuse_client.fetch_scores(
        trace_id=trace_id, queue_id=queue_id, limit=100, enrich=True
    )
    if not scores:
        return None
    scores.sort(key=lambda s: s.get("timestamp") or "", reverse=True)
    return scores[0]


def _score_passed(score: dict[str, Any], threshold: float) -> bool | None:
    val = score.get("value")
    dtype = (score.get("data_type") or "").upper()
    if dtype == "BOOLEAN":
        if isinstance(val, bool):
            return val
        return str(val).strip().lower() in ("true", "1", "yes")
    if isinstance(val, (int, float)):
        return float(val) >= threshold
    try:
        return float(val) >= threshold
    except (TypeError, ValueError):
        return None


def _locate_jsonl(dataset_path: str, sample_id: str) -> tuple[str, int, dict[str, Any]] | None:
    for root, _dirs, files in os.walk(dataset_path):
        for fn in files:
            if not fn.endswith(".jsonl"):
                continue
            fp = os.path.join(root, fn)
            try:
                with open(fp, encoding="utf-8") as f:
                    lines = f.readlines()
            except Exception:
                continue
            for i, line in enumerate(lines):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if str(obj.get("sample_id")) == sample_id:
                    return fp, i, obj
    return None


def reflow(config: dict[str, Any]) -> dict[str, Any]:
    """拉取标注队列中 COMPLETED 项，取人工分值回写本地 jsonl metadata.hitl。"""
    hitl = config.get("hitl") or {}
    if not hitl.get("enabled", True):
        return {"skipped": "hitl disabled"}
    qid = resolve_queue_id(hitl.get("queue_name", "AgentPortCore"))
    if not qid:
        return {"error": "annotation queue not found", "queue_name": hitl.get("queue_name")}

    state = load_state(config)
    items = list_items(qid, status="COMPLETED")
    stats = {"queue_name": hitl.get("queue_name"), "queue_id": qid,
             "completed_items": len(items), "updated": 0, "missing_state": 0,
             "missing_score": 0, "not_found_in_jsonl": 0, "details": []}

    for it in items:
        oid = it.get("object_id")
        if not oid:
            continue
        meta = state.get(oid)
        if not meta:
            stats["missing_state"] += 1
            continue
        tid = meta.get("trace_id") or oid
        sid = str(meta.get("sample_id") or "")
        dataset_path = meta.get("dataset_path")
        if not dataset_path or not os.path.exists(dataset_path):
            dataset_path = os.path.join(EVAL_ROOT, "datasets")
        score = _fetch_human_score(oid, qid)
        if not score:
            stats["missing_score"] += 1
            continue
        loc = _locate_jsonl(dataset_path, sid)
        if not loc:
            stats["not_found_in_jsonl"] += 1
            continue
        fp, idx, obj = loc
        threshold = float(obj.get("threshold", 0.5))
        passed = _score_passed(score, threshold)
        hitl_meta = {
            "trace_id": tid,
            "annotation_score": score.get("value"),
            "annotation_data_type": score.get("data_type"),
            "annotation_comment": score.get("comment"),
            "annotation_passed": passed,
            "reviewed_at": it.get("completed_at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source": "langfuse_annotation_queue",
        }
        obj.setdefault("metadata", {})["hitl"] = hitl_meta
        with open(fp, encoding="utf-8") as f:
            lines = f.readlines()
        if idx < len(lines):
            lines[idx] = json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n"
            with open(fp, "w", encoding="utf-8") as f:
                f.writelines(lines)
            stats["updated"] += 1
            stats["details"].append({"sample_id": sid, "file": os.path.relpath(fp, EVAL_ROOT),
                                     "score": score.get("value"), "passed": passed})
        # 已回流的 trace 从 state 标记，避免重复处理（保留记录但加 reflowed_at）
        state[oid]["reflowed_at"] = hitl_meta["reviewed_at"]
    save_state(config, state)
    return stats


# ── 入口：门禁跑完后自动入队（软流程） ───────────────────────────────────────


def auto_enqueue(result: Any, config: dict[str, Any], dataset_path: str,
                 *, log=print) -> dict[str, Any]:
    """run_experiment 平台测量成功后调用：提取候选 → 幂等入队 → 写 state。

    任何异常都吞掉（返回 error 字段），绝不影响门禁决策。
    """
    hitl = config.get("hitl") or {}
    if not hitl.get("enabled", True):
        return {"skipped": "hitl disabled"}
    try:
        candidates = collect_candidates(result, config)
        if not candidates:
            return {"enqueued": 0, "candidates": 0}
        qid = resolve_queue_id(hitl.get("queue_name", "AgentPortCore"))
        if not qid:
            return {"error": "annotation queue not found", "queue_name": hitl.get("queue_name")}
        res = enqueue_traces(qid, [c["trace_id"] for c in candidates])
        record_enqueued(config, candidates, dataset_path)
        log(f"[hitl] enqueued {len(res['enqueued'])} (skipped {len(res['skipped'])}) "
            f"samples to queue '{hitl.get('queue_name')}'")
        if res["errors"]:
            log(f"[hitl] enqueue errors: {len(res['errors'])}")
        return {"queue_id": qid, "candidates": len(candidates),
                "enqueued": len(res["enqueued"]), "skipped": len(res["skipped"]),
                "errors": res["errors"]}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}