"""L3 人工标注闭环（HITL）：低分样本入队 + 人工结果回流。

平台契约（Langfuse v4.88，自托管 events_only 模式）：
  * 入队：POST /api/public/annotation-queues/{qid}/items  body={objectId: trace_id, objectType: "TRACE"}
  * 列项：GET  /api/public/annotation-queues/{qid}/items  分页 cursor
  * 人工分值：GET /api/public/v3/scores?traceId=...  按队列 scoreConfigIds 过滤
    （旧 /api/public/scores 与 /v2/scores 在 v4 返回 404，必须用 v3）

门禁决策永远以本地离线先算为准，本模块仅做「样本送入队列」与「标注结果回写」，
不参与 PASS/BLOCK 判定；任何异常都不影响门禁（软流程）。
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from eval import EVAL_ROOT


def _credentials() -> tuple[str, str]:
    base = (os.environ.get("LANGFUSE_BASE_URL") or "").rstrip("/")
    pk = os.environ.get("LANGFUSE_PUBLIC_KEY") or ""
    sk = os.environ.get("LANGFUSE_SECRET_KEY") or ""
    auth = base64.b64encode(f"{pk}:{sk}".encode()).decode()
    return base, auth


def _http_json(method: str, path: str, body: Any = None, timeout: int = 20) -> tuple[int, Any]:
    base, auth = _credentials()
    if not base:
        return -1, "langfuse not configured"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base + path, data=data, method=method,
        headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode()
            try:
                return resp.getcode(), json.loads(raw)
            except Exception:
                return resp.getcode(), raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode()[:1200]
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw
    except Exception as e:  # network
        return -1, f"{type(e).__name__}: {e}"


# ── 队列解析与列项 ──────────────────────────────────────────────────────────


def resolve_queue_id(name: str) -> str | None:
    cursor: str | None = None
    while True:
        qs = f"?limit=100&cursor={urllib.parse.quote(cursor)}" if cursor else "?limit=100"
        code, data = _http_json("GET", f"/api/public/annotation-queues{qs}")
        if code != 200 or not isinstance(data, dict):
            return None
        for q in data.get("data") or []:
            if q.get("name") == name:
                return q.get("id")
        cursor = (data.get("meta") or {}).get("cursor")
        if not cursor:
            return None


def get_queue(qid: str) -> dict[str, Any] | None:
    code, data = _http_json("GET", f"/api/public/annotation-queues/{qid}")
    return data if code == 200 and isinstance(data, dict) else None


def list_items(qid: str, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        parts = [f"limit={limit}"]
        if status:
            parts.append(f"status={status}")
        if cursor:
            parts.append(f"cursor={urllib.parse.quote(cursor)}")
        code, data = _http_json("GET", f"/api/public/annotation-queues/{qid}/items?{'&'.join(parts)}")
        if code != 200 or not isinstance(data, dict):
            break
        batch = data.get("data") or []
        out.extend(batch)
        cursor = (data.get("meta") or {}).get("cursor")
        if not cursor or len(batch) < limit:
            break
    return out


# ── 入队（幂等） ────────────────────────────────────────────────────────────


def enqueue_traces(qid: str, trace_ids: list[str]) -> dict[str, Any]:
    """把 trace_id 列表推入标注队列，已存在的 objectId 自动跳过（幂等）。"""
    existing = {it.get("objectId") for it in list_items(qid) if it.get("objectId")}
    enqueued: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []
    for tid in trace_ids:
        if not tid or tid in existing:
            skipped.append(tid)
            continue
        code, data = _http_json("POST", f"/api/public/annotation-queues/{qid}/items",
                                {"objectId": tid, "objectType": "TRACE"})
        if code == 200 and isinstance(data, dict) and data.get("id"):
            enqueued.append(tid)
            existing.add(tid)
        else:
            errors.append(f"{tid}: HTTP {code} {str(data)[:120]}")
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
        prev = state.get(tid) or {}
        state[tid] = {**prev, **c, "dataset_path": dataset_path}
        n += 1
    save_state(config, state)
    return n


# ── 回流：拉取已完成标注 → v3 scores 取人工值 → 回写 jsonl ──────────────────


def _fetch_human_score(trace_id: str, score_config_ids: list[str]) -> dict[str, Any] | None:
    # v3 返回的 score 对象不含 configId 字段，必须把 scoreConfigId 作为查询参数传入过滤
    cfg_ids = list(score_config_ids or [])
    matched: list[dict[str, Any]] = []
    queries = [f"/api/public/v3/scores?traceId={trace_id}&configId={c}&limit=50" for c in cfg_ids]
    if not queries:
        queries = [f"/api/public/v3/scores?traceId={trace_id}&limit=50"]
    for path in queries:
        code, data = _http_json("GET", path)
        if code == 200 and isinstance(data, dict):
            matched.extend(data.get("data") or [])
    if not matched:
        return None
    matched.sort(key=lambda s: s.get("timestamp") or s.get("createdAt") or "", reverse=True)
    return matched[0]


def _score_passed(score: dict[str, Any], threshold: float) -> bool | None:
    val = score.get("value")
    dtype = (score.get("dataType") or "").upper()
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
    queue = get_queue(qid) or {}
    score_config_ids = list(queue.get("scoreConfigIds") or [])

    state = load_state(config)
    items = list_items(qid, status="COMPLETED")
    stats = {"queue_name": hitl.get("queue_name"), "queue_id": qid,
             "completed_items": len(items), "updated": 0, "missing_state": 0,
             "missing_score": 0, "not_found_in_jsonl": 0, "details": []}

    for it in items:
        tid = it.get("objectId")
        if not tid:
            continue
        meta = state.get(tid)
        if not meta:
            stats["missing_state"] += 1
            continue
        sid = str(meta.get("sample_id") or "")
        dataset_path = meta.get("dataset_path")
        if not dataset_path or not os.path.exists(dataset_path):
            dataset_path = os.path.join(EVAL_ROOT, "datasets")
        score = _fetch_human_score(tid, score_config_ids)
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
            "annotation_data_type": score.get("dataType"),
            "annotation_comment": score.get("comment"),
            "annotation_passed": passed,
            "reviewed_at": it.get("completedAt") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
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
        state[tid]["reflowed_at"] = hitl_meta["reviewed_at"]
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
