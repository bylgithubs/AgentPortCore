"""四层防护评测：统一测量 + 本地决策（方案 §6.5 / §6.6 / §6.7）。

测量与决策解耦：
  * 平台（Langfuse v4 Experiment）只负责测量：``data=`` 直传本地 jsonl，
    L1 确定性分作为 code evaluator 复算落库，生成 experiment_url 留痕。
  * 本地脚本负责决策：读 ``gate_config.yaml`` 阈值，对照门禁规则给出
    ``PASS/BLOCK`` 与 exit code，门禁结论以**本地离线先算**为准。

四层防护：
  1. 离线 L1 硬门禁：零外部依赖，永远能产出门禁结论，失败即阻断。
  2. v4 统一测量：L1/L2 同口径复算落库（L2 judge 复用本地 score_l2_sample），L3 取分。
  3. 本地决策：阈值判定 + exit code 拦截。
  4. 降级逃生：平台不可用默认 fail-closed；``--allow-platform-degraded`` 显式放行并留审计。

用法：
  python eval/scripts/run_experiment.py --only-l1                 # PR 阻塞门禁
  python eval/scripts/run_experiment.py --dataset merge            # merge 全量
  python eval/scripts/run_experiment.py --dataset merge --allow-platform-degraded
  python eval/scripts/run_experiment.py --json > eval/reports/latest-gate.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import queue
import sys
import threading
import time
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dotenv import load_dotenv

load_dotenv()

from eval import EVAL_ROOT
from eval.hitl import auto_enqueue
from eval.l1_gate import L1_EVALUATORS, aggregate_l1_score, run_l1_gate_offline
from eval.l2_judge import L2_EVALUATORS, aggregate_l2_score
from eval.l3_gate import L3_EVALUATORS, aggregate_l3_score
from eval.loader import load_samples_from_path
from eval.report import gate_report_to_eval_report

CONFIG_PATH = os.path.join(EVAL_ROOT, "gate_config.yaml")
REPORT_PATH = os.path.join(EVAL_ROOT, "reports", "latest-gate.json")
EVAL_REPORT_PATH = os.path.join(EVAL_ROOT, "reports", "latest.json")
SNAPSHOT_DIR = os.path.join(EVAL_ROOT, "reports", "snapshots")


# ── 配置加载 ───────────────────────────────────────────────────────────────


def load_config(path: str = CONFIG_PATH) -> dict[str, Any]:
    import yaml

    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def resolve_dataset_path(config: dict[str, Any], dataset: str) -> str:
    datasets = config.get("datasets") or {}
    if dataset in datasets:
        return os.path.join(PROJECT_ROOT, datasets[dataset])
    return os.path.join(PROJECT_ROOT, dataset)


# ── 样本 → v4 item（同一份 dict 既喂 v4 也喂离线门禁） ─────────────────────


def resolve_trace_id(item: dict[str, Any]) -> str | None:
    """统一解析样本的业务 trace_id（追踪-评测关联键）。

    解析优先级：metadata.trace_id → expected.trace_id → metadata.run_id → None。
    业务约定 trace_id == run_id（见 observability.trace_view_links），因此
    metadata.run_id 也可作为追踪定位键。L1 golden 样本把 trace_id 放在
    expected/metadata（gen_golden_traces 写入），生产样本放在 metadata（extract
    写入）。无 trace_id 的合成样本返回 None，此时失败日志仅能给平台复算 trace 链接。
    """
    meta = item.get("metadata") or {}
    if isinstance(meta, dict):
        tid = meta.get("trace_id")
        if tid:
            return str(tid)
    exp = item.get("expected_output") or item.get("expected") or {}
    if isinstance(exp, dict):
        tid = exp.get("trace_id")
        if tid:
            return str(tid)
    if isinstance(meta, dict):
        rid = meta.get("run_id")
        if rid:
            return str(rid)
    return None


def to_v4_items(path: str) -> list[dict[str, Any]]:
    samples = load_samples_from_path(path)
    items: list[dict[str, Any]] = []
    for s in samples:
        base_meta = dict(s.metadata or {})
        item = {
            "input": s.query or s.sample_id,
            "expected_output": s.expected,
            "metadata": {
                **base_meta,
                "sample_id": s.sample_id,
                "tags": list(s.tags or []),
                "level": s.level,
                "threshold": s.threshold,
            },
        }
        # 统一透传业务 trace_id 到 item.metadata，使 v4 侧/HITL/失败日志都能关联
        # 到原始业务 trace（而不仅是平台复算生成的临时 trace）。
        tid = resolve_trace_id(item)
        if tid:
            item["metadata"]["trace_id"] = tid
        item["metadata"]["sample_id"] = s.sample_id
        items.append(item)
    return items


# ── 第一层：离线 L1 硬门禁（永远先算，零外部依赖） ──────────────────────────


def offline_l1(items: list[dict[str, Any]]) -> dict[str, Any]:
    return run_l1_gate_offline(items)


# ── 第二层：v4 统一测量（平台算分落库，本地只取分） ─────────────────────────


def _item_get(item: Any, key: str) -> Any:
    if isinstance(item, dict):
        return item.get(key)
    return getattr(item, key, None)


def offline_replay_task(*, item: Any, **_kwargs: Any) -> Any:
    """默认 task：离线回放 golden expected_output，不调用真实 SUT。

    L1/L2/L3 复算不依赖真实 output（只读 expected_output / metadata / tags），
    因此回放即可让 v4 跑完所有条目并落库 L1/L2/L3 分，门禁统一从 v4 返回结果取分。
    """
    return _item_get(item, "expected_output")


def _platform_health_ok(base_url: str, timeout: float = 3.0) -> tuple[bool, str | None]:
    """前置轻量健康检查，避免平台不可达时 SDK 内部长时间重试卡住决策。"""
    import urllib.error
    import urllib.request

    url = base_url.rstrip("/") + "/api/public/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            code = resp.getcode()
            if 200 <= code < 300:
                return True, None
            return False, f"health check HTTP {code}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def run_platform_measurement(
    config: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    run_name: str | None = None,
    task: Any = None,
    evaluators: list[Any] | None = None,
    run_evaluators: list[Any] | None = None,
    max_concurrency: int = 10,
    experiment_name: str | None = None,
    source_tag: str = "agentportcore-run_experiment",
) -> tuple[bool, Any, str | None]:
    """调用 Langfuse v4 run_experiment。返回 (ok, result_or_None, error_msg_or_None)。

    成功判定必须满足：健康检查通过 + run_experiment 不抛异常 + 返回的
    experiment_url 非空（SDK 在 auth 失败时会静默降级返回空 url，不能算成功）。

    平台测量管线单一事实来源：L1/L2/L3 主门禁与 RAG 检索质量门禁共用本函数，
    仅通过 ``task`` / ``evaluators`` / ``run_evaluators`` 注入各自的测量逻辑，
    健康检查、超时守护、降级判定完全一致，禁止双轨。默认参数对齐主门禁
    （离线回放 task + L1/L2/L3 evaluator）。
    """
    try:
        from langfuse import Langfuse
    except Exception as exc:  # pragma: no cover - 环境缺依赖
        return False, None, f"langfuse sdk unavailable: {exc}"

    lf_cfg = config.get("langfuse") or {}
    base_url = os.environ.get("LANGFUSE_BASE_URL") or lf_cfg.get("base_url") or ""
    if not base_url:
        return False, None, "LANGFUSE_BASE_URL not configured"

    ok, err = _platform_health_ok(base_url)
    if not ok:
        return False, None, f"platform unreachable: {err}"

    experiment_name = experiment_name or lf_cfg.get("experiment_name", "agentportcore-eval")
    # 消费 gate_config.langfuse.timeout_seconds：实验执行超时视为测量失败（方案 §7），
    # 进入 fail-closed（除非显式 --allow-platform-degraded），避免平台 hang 住时 CI 无限等待。
    # 用 daemon 线程 + 队列实现"超时即放弃"：超时后主线程立即返回，不等待后台子线程
    # （Python 无法强制 kill 线程，但 daemon 线程随进程退出回收，CI 作业结束即终止）。
    timeout_s = float(lf_cfg.get("timeout_seconds") or 120)

    def _invoke() -> Any:
        client = Langfuse()
        return client.run_experiment(
            name=experiment_name,
            run_name=run_name,
            data=items,
            task=task if task is not None else offline_replay_task,
            evaluators=evaluators
            if evaluators is not None
            else (list(L1_EVALUATORS) + list(L2_EVALUATORS) + list(L3_EVALUATORS)),
            run_evaluators=run_evaluators
            if run_evaluators is not None
            else ([aggregate_l1_score, aggregate_l2_score, aggregate_l3_score]),
            max_concurrency=max_concurrency,
            metadata={"source": source_tag, "config_version": config.get("version", 1)},
        )

    result_q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

    def _worker() -> None:
        try:
            result_q.put(("ok", _invoke()))
        except BaseException as exc:
            result_q.put(("err", exc))

    worker = threading.Thread(target=_worker, daemon=True, name="run-experiment-timeout-guard")
    worker.start()
    try:
        tag, payload = result_q.get(timeout=timeout_s)
    except queue.Empty:
        return False, None, f"run_experiment timed out after {timeout_s:.0f}s (measurement failed → fail-closed)"
    if tag == "err":
        return False, None, f"{type(payload).__name__}: {payload}"
    result = payload

    experiment_url = getattr(result, "experiment_url", None)
    if not experiment_url:
        return False, None, "run_experiment returned empty experiment_url (auth/emit degraded)"
    return True, result, None


# ── L2/L3 取分（终态：直接从 Langfuse v4 Experiment 返回结果提取） ──────────


def _sid_of(ir: Any) -> str:
    item = getattr(ir, "item", None) or {}
    if isinstance(item, dict):
        meta = item.get("metadata") or {}
        return str(item.get("sample_id") or meta.get("sample_id") or "")
    return ""


def _aggregate_v4_layer(result: Any, eval_names: set[str]) -> dict[str, Any]:
    """从 v4 ``result.item_results`` 聚合某层的均分 / 失败明细 / 最低分样本。

    门禁 L2/L3 分唯一事实来源：v4 平台统一测量落库的 item-level 分数。
    无任何该层分数时 avg 默认为 1.0（与原 runner 空集口径一致，避免空数据集误阻断）。
    """
    vals: list[float] = []
    failures: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    for ir in getattr(result, "item_results", []) or []:
        sid = _sid_of(ir)
        for ev in getattr(ir, "evaluations", []) or []:
            if getattr(ev, "name", None) not in eval_names:
                continue
            v = getattr(ev, "value", None)
            if isinstance(v, (int, float)):
                vals.append(float(v))
                if sid:
                    samples.append({"sample_id": sid, "score": float(v)})
            if _is_gate_eval_failed(ev):
                failures.append(
                    {
                        "sample_id": sid,
                        "score": v,
                        "details": getattr(ev, "metadata", None) or {},
                    }
                )
    avg = round(sum(vals) / len(vals), 4) if vals else 1.0
    samples.sort(key=lambda x: x["score"])
    return {"avg": avg, "fail_count": len(failures), "total": len(vals), "failures": failures, "samples": samples}


def collect_layer_scores_from_result(result: Any) -> dict[str, dict[str, Any]]:
    """从 v4 返回结果提取 L2/L3 门禁分（平台测量即决策源，不再本地 runner 复算）。"""
    return {
        "l2": _aggregate_v4_layer(result, {"l2_judge"}),
        "l3": _aggregate_v4_layer(result, {"l3_golden", "l3_fault"}),
    }


# 平台侧门禁 evaluator 白名单：只有这些 evaluator 的 metadata.passed=False 才计入失败明细。
# latency 等客观指标不进失败样本列表（其阈值在决策层单独判定，不属于样本级失败）。
_GATE_EVALUATOR_NAMES = {"l1_deterministic", "l2_judge", "l3_golden", "l3_fault"}
# avg 阈值击穿时，失败明细中追加的最低分样本数（drill-down，即使单样本未失败）
_AVG_OFFENDER_LIMIT = 10


# ── 失败样本提取（sample_id + trace 链接，供失败日志输出） ──────────────────


def _trace_url(base_url: str | None, trace_id: str | None) -> str | None:
    """Langfuse 平台单 trace 直链（trace_id 须为平台 32-hex）。"""
    if not base_url or not trace_id:
        return None
    return f"{base_url.rstrip('/')}/trace/{trace_id}"


def _trace_view_base() -> str | None:
    """统一追踪入口基址（引擎 /trace-view/{trace_id} 路由，Langfuse+Tempo+审计三跳）。

    由环境变量 EVAL_TRACE_VIEW_BASE_URL 配置（如 http://localhost:8000）；
    未配置时不输出统一入口链接，仅给 Langfuse 平台直链。
    """
    base = (os.environ.get("EVAL_TRACE_VIEW_BASE_URL") or "").strip()
    return base or None


def _trace_view_url(trace_id: str | None) -> str | None:
    base = _trace_view_base()
    if not base or not trace_id:
        return None
    return f"{base.rstrip('/')}/trace-view/{trace_id}"


def _is_gate_eval_failed(ev: Any) -> bool:
    """平台侧单条 evaluation 是否判定为样本级失败（阈值感知）。

    优先读 evaluator 写入的 ``metadata.passed``（与本地同口径复算），为 False 即失败；
    无 passed 字段时回退到 ``value < 1.0``（仅对 L1 这类 1.0 硬阈值 evaluator 有效）。
    非门禁 evaluator（如 latency）不在白名单内，不会被误报为失败。
    """
    name = getattr(ev, "name", None)
    if name not in _GATE_EVALUATOR_NAMES:
        return False
    meta = getattr(ev, "metadata", None) or {}
    if isinstance(meta, dict) and "passed" in meta:
        return meta["passed"] is False
    value = getattr(ev, "value", None)
    return isinstance(value, (int, float)) and float(value) < 1.0


def collect_failures(
    l1: dict[str, Any],
    layers: dict[str, dict[str, Any]],
    result: Any | None,
    base_url: str | None,
    items: list[dict[str, Any]] | None = None,
    avg_failed_layers: set[str] | None = None,
) -> list[dict[str, Any]]:
    """合并 L1/L2/L3 离线失败与平台侧门禁失败，输出失败样本 ID + trace 链接。

    追踪-评测一体化关联：
      * ``trace_url``：Langfuse 平台复算 trace 直链（来自 v4 ir.trace_id，32-hex），
        平台可用时才有；L1 离线失败（result=None）此字段为空。
      * ``trace_view_url``：统一追踪入口 /trace-view/{业务 trace_id}（Langfuse+Tempo+
        审计三跳），来自样本 metadata/expected 的业务 trace_id；需配置
        EVAL_TRACE_VIEW_BASE_URL。L1 离线失败若样本有业务 trace_id 也能给出此链接。
      * ``trace_id``：业务 trace_id（若有），便于无统一入口时手动定位。
    去重键为 (layer, sample_id)，同一样本在多层失败会分别列出。
    """
    # 平台复算 trace：sample_id → 平台 hex trace_url
    trace_by_sample: dict[str, str] = {}
    # 业务 trace：sample_id → 业务 trace_id（来自原始样本，与平台复算 trace 解耦）
    biz_trace_by_sample: dict[str, str] = {}
    if items:
        for it in items:
            sid = str((it.get("metadata") or {}).get("sample_id") or it.get("sample_id") or "")
            if sid:
                tid = resolve_trace_id(it)
                if tid:
                    biz_trace_by_sample[sid] = tid
    platform_failed: dict[str, list[dict[str, Any]]] = {}
    if result is not None:
        for ir in getattr(result, "item_results", []) or []:
            item = getattr(ir, "item", None) or {}
            if isinstance(item, dict):
                meta = item.get("metadata") or {}
                sid = str(item.get("sample_id") or meta.get("sample_id") or "")
            else:
                sid = ""
            tid = getattr(ir, "trace_id", None)
            if sid and tid:
                trace_by_sample[sid] = _trace_url(base_url, tid)
            bad: list[dict[str, Any]] = []
            for ev in getattr(ir, "evaluations", []) or []:
                if _is_gate_eval_failed(ev):
                    bad.append(
                        {
                            "name": getattr(ev, "name", None),
                            "value": getattr(ev, "value", None),
                            "comment": getattr(ev, "comment", None),
                        }
                    )
            if bad and sid:
                platform_failed.setdefault(sid, []).extend(bad)

    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def _entry(sid: str) -> dict[str, Any]:
        biz_tid = biz_trace_by_sample.get(sid)
        return {
            "trace_url": trace_by_sample.get(sid),
            "trace_view_url": _trace_view_url(biz_tid),
            "trace_id": biz_tid,
        }

    def _add(layer: str, f: dict[str, Any]) -> None:
        sid = str(f.get("sample_id", ""))
        if not sid or (layer, sid) in seen:
            return
        seen.add((layer, sid))
        out.append(
            {
                "sample_id": sid,
                "layer": layer,
                "score": f.get("score"),
                **_entry(sid),
                "evaluations": platform_failed.get(sid, []),
                "details": f.get("details"),
            }
        )

    for f in l1.get("failures") or []:
        _add("L1", f)
    for f in (layers.get("l2") or {}).get("failures") or []:
        _add("L2", f)
    for f in (layers.get("l3") or {}).get("failures") or []:
        _add("L3", f)
    # 平台侧门禁失败但离线未检出的（理论上离线与平台同口径不会出现，留作兜底）
    for sid, evs in platform_failed.items():
        if any(s == sid for (_, s) in seen):
            continue
        out.append(
            {
                "sample_id": sid,
                "layer": "platform",
                **_entry(sid),
                "evaluations": evs,
            }
        )
    # avg 阈值击穿：无单样本失败时也要列出拉低均值的最低分样本（drill-down + trace 链接）
    for layer in sorted(avg_failed_layers or ()):
        layer_samples = (layers.get(layer.lower()) or {}).get("samples") or []
        for s in layer_samples[:_AVG_OFFENDER_LIMIT]:
            sid = str(s.get("sample_id", ""))
            if not sid or (layer, sid) in seen:
                continue
            seen.add((layer, sid))
            out.append(
                {
                    "sample_id": sid,
                    "layer": layer,
                    "score": s.get("score"),
                    "reason": "avg_below_threshold",
                    **_entry(sid),
                }
            )
    return out


# ── 第三层：本地决策（阈值判定 + exit code） ────────────────────────────────


def collect_latency_stats(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """从样本 metadata.latency_ms 采集端到端耗时统计（追踪-评测 SLO 维度）。

    只有生产回放样本（extract_production_samples 写入 metadata.latency_ms）携带
    真实耗时；合成/golden 样本无该字段。返回 None 表示无可用 latency 数据，
    此时 latency SLO 显式跳过（不阻断），避免无数据时误判。
    """
    vals: list[float] = []
    for it in items:
        meta = it.get("metadata") or {}
        if isinstance(meta, dict):
            v = meta.get("latency_ms")
            if isinstance(v, (int, float)) and v > 0:
                vals.append(float(v))
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    p95_idx = max(0, math.ceil(0.95 * n) - 1)
    return {
        "count": n,
        "avg": round(sum(s) / n, 2),
        "p95": round(s[p95_idx], 2),
        "max": round(s[-1], 2),
    }


def collect_token_stats(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """从样本 metadata.tokens_used 采集 token 用量统计（追踪-评测成本维度）。

    只有生产回放样本（extract_production_samples 写入 metadata.tokens_used，
    源自 run.token_usage）携带真实用量；合成/golden 样本无该字段。返回 None
    表示无可用 token 数据，此时 token 阈值显式跳过（不阻断），报告不展示。
    与 collect_latency_stats 对称。
    """
    vals: list[float] = []
    for it in items:
        meta = it.get("metadata") or {}
        if isinstance(meta, dict):
            v = meta.get("tokens_used")
            if isinstance(v, (int, float)) and v > 0:
                vals.append(float(v))
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    p95_idx = max(0, math.ceil(0.95 * n) - 1)
    return {
        "count": n,
        "avg": round(sum(s) / n, 2),
        "p95": round(s[p95_idx], 2),
        "max": round(s[-1], 2),
    }


def decide(
    config: dict[str, Any],
    l1: dict[str, Any],
    layers: dict[str, dict[str, Any]],
    *,
    only_l1: bool,
    platform_ok: bool,
    allow_degraded: bool,
    latency_stats: dict[str, Any] | None = None,
    token_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    thresholds = config.get("thresholds") or {}
    rules = config.get("gate_rules") or {}
    reasons: list[str] = []
    passed = True
    degrade_used = False
    avg_failed: set[str] = set()

    # L1 硬门禁：以离线为准，零失败才通过（不依赖平台）
    l1_fail = int(l1.get("fail_count", 0))
    if l1_fail > 0:
        passed = False
        reasons.append(f"L1 hard gate failed: {l1_fail} failures (need 0)")
    else:
        reasons.append(f"L1 hard gate passed: 0 failures, avg={l1.get('avg')}")

    if only_l1:
        return {
            "passed": passed,
            "reasons": reasons,
            "degrade_used": False,
            "avg_failed_layers": set(),
            "l1": l1,
            "layers": {},
        }

    # 平台可用性：不可用且未显式降级 → fail-closed
    if not platform_ok:
        if allow_degraded and bool((config.get("degrade") or {}).get("allow_override", True)):
            # 降级逃生：仅以 L1 本地门禁为准（L1 永远生效、不可绕过），跳过 L2/L3 阈值与 total，
            # 避免平台不可用时因 L2/L3 测量缺失而误阻断。
            degrade_used = True
            reasons.append(
                "platform measurement unavailable; allowed degraded (--allow-platform-degraded), deciding by L1 local gate only"
            )
            return {
                "passed": passed,
                "reasons": reasons,
                "degrade_used": True,
                "avg_failed_layers": avg_failed,
                "l1": l1,
                "layers": layers,
            }
        passed = False
        reasons.append("platform measurement unavailable and not degraded → fail-closed (BLOCK)")
        return {
            "passed": passed,
            "reasons": reasons,
            "degrade_used": False,
            "avg_failed_layers": avg_failed,
            "l1": l1,
            "layers": layers,
        }

    # L2 阈值
    l2 = layers.get("l2") or {}
    l2_avg = float(l2.get("avg", 0.0))
    l2_min = float(thresholds.get("l2", rules.get("l2_min_score", 0.8)))
    if l2_avg < l2_min:
        passed = False
        avg_failed.add("L2")
        reasons.append(f"L2 score {l2_avg:.4f} below threshold {l2_min}")
    else:
        reasons.append(f"L2 score {l2_avg:.4f} >= {l2_min}")

    # L3 阈值
    l3 = layers.get("l3") or {}
    l3_avg = float(l3.get("avg", 0.0))
    l3_min = float(thresholds.get("l3", rules.get("l3_min_score", 0.9)))
    if l3_avg < l3_min:
        passed = False
        avg_failed.add("L3")
        reasons.append(f"L3 score {l3_avg:.4f} below threshold {l3_min}")
    else:
        reasons.append(f"L3 score {l3_avg:.4f} >= {l3_min}")

    # latency SLO（追踪-评测一体化维度）：仅当样本携带真实 latency_ms（生产回放）
    # 时判定；合成样本无数据则显式跳过，避免无数据误阻断。消费 gate_config 中
    # max_latency_p95_ms（此前为死代码，本次打通）。
    max_lat = thresholds.get("max_latency_p95_ms") or rules.get("max_latency_p95_ms")
    if latency_stats and latency_stats.get("count", 0) > 0 and max_lat:
        p95 = float(latency_stats["p95"])
        if p95 > float(max_lat):
            passed = False
            reasons.append(
                f"latency p95 {p95:.0f}ms exceeds SLO {max_lat}ms "
                f"(n={latency_stats['count']}, avg={latency_stats['avg']:.0f}ms, max={latency_stats['max']:.0f}ms)"
            )
        else:
            reasons.append(
                f"latency p95 {p95:.0f}ms <= SLO {max_lat}ms "
                f"(n={latency_stats['count']}, avg={latency_stats['avg']:.0f}ms)"
            )
    else:
        reasons.append(
            "latency SLO skipped: no per-sample latency_ms data "
            "(need production replay samples; gate_config.max_latency_p95_ms="
            f"{max_lat!r})"
        )

    # token_cost SLO（追踪-评测一体化成本维度）：仅当样本携带真实 tokens_used
    # （生产回放）时判定；无数据或 max_tokens_avg 未配置（null）则显式跳过。
    max_tokens = rules.get("max_tokens_avg")
    if token_stats and token_stats.get("count", 0) > 0 and max_tokens:
        avg_tok = float(token_stats["avg"])
        if avg_tok > float(max_tokens):
            passed = False
            reasons.append(
                f"token avg {avg_tok:.0f} exceeds SLO {max_tokens} "
                f"(n={token_stats['count']}, p95={token_stats['p95']:.0f}, max={token_stats['max']:.0f})"
            )
        else:
            reasons.append(
                f"token avg {avg_tok:.0f} <= SLO {max_tokens} "
                f"(n={token_stats['count']}, p95={token_stats['p95']:.0f}, max={token_stats['max']:.0f})"
            )
    else:
        reasons.append(
            "token SLO skipped: no per-sample tokens_used data or max_tokens_avg unset "
            "(need production replay samples; gate_config.max_tokens_avg="
            f"{max_tokens!r})"
        )

    # 加权总分 total（方案 §6.3）：total = Σ(layer_avg × weight)，低于 overall 阈值即阻断。
    # 与分层阈值双重判定，任一不满足即 BLOCK。
    weights = config.get("weights") or {"L1": 0.40, "L2": 0.35, "L3": 0.25}
    l1_avg = float(l1.get("avg", 0.0))
    total = round(
        l1_avg * float(weights.get("L1", 0.0))
        + l2_avg * float(weights.get("L2", 0.0))
        + l3_avg * float(weights.get("L3", 0.0)),
        4,
    )
    overall_min = float(thresholds.get("overall", 0.75))
    layers_out = {"L1": l1_avg, "L2": l2_avg, "L3": l3_avg, "total": total}
    if total < overall_min:
        passed = False
        reasons.append(f"weighted total {total:.4f} below threshold {overall_min} (weights={weights})")
    else:
        reasons.append(f"weighted total {total:.4f} >= {overall_min} (weights={weights})")

    return {
        "passed": passed,
        "reasons": reasons,
        "degrade_used": degrade_used,
        "avg_failed_layers": avg_failed,
        "l1": l1,
        "layers": layers_out,
    }


# ── 第四层：降级审计日志 ────────────────────────────────────────────────────


def audit(config: dict[str, Any], lines: list[str]) -> None:
    log_path = (config.get("degrade") or {}).get("audit_log")
    if not log_path:
        return
    full = log_path if os.path.isabs(log_path) else os.path.join(PROJECT_ROOT, log_path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with open(full, "a", encoding="utf-8") as f:
        for line in lines:
            f.write(f"{stamp} {line}\n")


# ── 主流程 ─────────────────────────────────────────────────────────────────


def _print_summary(
    decision: dict[str, Any],
    experiment_url: str | None,
    duration: float,
    failures: list[dict[str, Any]] | None = None,
) -> None:
    print()
    print("=" * 64)
    print("  AgentPortCore Eval Gate (4-layer)")
    print("=" * 64)
    for r in decision["reasons"]:
        print(f"  - {r}")
    print("-" * 64)
    if experiment_url:
        print(f"  experiment_url: {experiment_url}")
    if not decision["passed"] and failures:
        print(f"  failing / low-score samples ({len(failures)} total, showing first 20):")
        for f in failures[:20]:
            parts = [f"sample={f.get('sample_id')}", f"layer={f.get('layer')}"]
            if f.get("reason"):
                parts.append(f"reason={f.get('reason')}")
            if f.get("score") is not None:
                parts.append(f"score={f.get('score')}")
            if f.get("trace_view_url"):
                parts.append(f"trace_view={f.get('trace_view_url')}")
            if f.get("trace_url"):
                parts.append(f"trace={f.get('trace_url')}")
            if not f.get("trace_view_url") and not f.get("trace_url") and f.get("trace_id"):
                parts.append(f"trace_id={f.get('trace_id')}")
            evs = f.get("evaluations") or []
            if evs:
                parts.append("evals=" + ",".join(f"{e.get('name')}={e.get('value')}" for e in evs))
            print("    - " + " ".join(parts))
        if len(failures) > 20:
            print(f"    ... and {len(failures) - 20} more (see report json)")
        print("-" * 64)
    print(f"  decision: {'PASS' if decision['passed'] else 'BLOCK'}  (degrade_used={decision['degrade_used']})")
    print(f"  duration: {duration:.2f}s")
    print("=" * 64)
    print()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run 4-layer eval gate: offline L1 + v4 measurement + local decision")
    parser.add_argument("--dataset", default="pr", help="pr | merge | stress | custom path (default: pr)")
    parser.add_argument("--only-l1", action="store_true", help="PR mode: offline L1 hard gate only, no platform call")
    parser.add_argument(
        "--allow-platform-degraded", action="store_true", help="allow pass when platform unavailable (audited)"
    )
    parser.add_argument(
        "--skip-hitl",
        action="store_true",
        help="skip auto-enqueue to annotation queue (default: enqueue on merge/full runs)",
    )
    parser.add_argument("--run-name", default=None, help="v4 experiment run name")
    parser.add_argument("--config", default=CONFIG_PATH)
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON decision")
    parser.add_argument("--report", default=REPORT_PATH)
    args = parser.parse_args(argv)

    t0 = time.time()
    config = load_config(args.config)
    dataset_path = resolve_dataset_path(config, args.dataset)
    items = to_v4_items(dataset_path)
    if not items:
        print(f"[gate] no samples loaded from {dataset_path}", file=sys.stderr)
        return 2

    # 追踪-评测一体化：采集样本携带的真实端到端耗时与 token 用量（仅生产回放样本有）
    latency_stats = collect_latency_stats(items)
    token_stats = collect_token_stats(items)

    # 第一层：离线 L1 硬门禁（永远先算）
    l1 = offline_l1(items)
    print(
        f"[gate] L1 offline: total={l1['total']} evaluated={l1['evaluated']} fail={l1['fail_count']} avg={l1['avg']} ({l1['duration_s']}s)"
    )
    if latency_stats:
        print(
            f"[gate] latency samples: n={latency_stats['count']} "
            f"p95={latency_stats['p95']:.0f}ms avg={latency_stats['avg']:.0f}ms max={latency_stats['max']:.0f}ms"
        )
    if token_stats:
        print(
            f"[gate] token samples: n={token_stats['count']} "
            f"avg={token_stats['avg']:.0f} p95={token_stats['p95']:.0f} max={token_stats['max']:.0f}"
        )

    experiment_url: str | None = None
    platform_ok = True
    platform_error: str | None = None
    layers: dict[str, dict[str, Any]] = {}
    result: Any = None
    hitl_result: dict[str, Any] = {"skipped": "only-l1 or platform unavailable"}

    if args.only_l1:
        decision = decide(
            config,
            l1,
            layers,
            only_l1=True,
            platform_ok=True,
            allow_degraded=False,
            latency_stats=latency_stats,
            token_stats=token_stats,
        )
    else:
        # 第二层：v4 统一测量（L1 复算落库 + 留痕）
        platform_ok, result, platform_error = run_platform_measurement(config, items, run_name=args.run_name)
        if platform_ok:
            experiment_url = getattr(result, "experiment_url", None)
            print(f"[gate] v4 measurement OK: {experiment_url}")
            # L3 HITL：把 L2 低分 / 高风险标签样本自动推入标注队列（软流程，不影响决策）
            if not args.skip_hitl:
                hitl_result = auto_enqueue(result, config, dataset_path)
        else:
            print(f"[gate] v4 measurement FAILED: {platform_error}", file=sys.stderr)
        # 取 L2/L3 门禁分：终态直接从 v4 返回结果提取（平台测量即决策源，不再本地 runner 复算）
        if platform_ok and result is not None:
            layers = collect_layer_scores_from_result(result)
        decision = decide(
            config,
            l1,
            layers,
            only_l1=False,
            platform_ok=platform_ok,
            allow_degraded=args.allow_platform_degraded,
            latency_stats=latency_stats,
            token_stats=token_stats,
        )

    base_url = os.environ.get("LANGFUSE_BASE_URL") or (config.get("langfuse") or {}).get("base_url") or None
    failures = collect_failures(
        l1,
        layers,
        result if platform_ok else None,
        base_url,
        items=items,
        avg_failed_layers=decision.get("avg_failed_layers"),
    )

    duration = time.time() - t0
    audit_lines: list[str] = []
    if decision["degrade_used"]:
        audit_lines.append(
            f"DEGRADED ALLOWED dataset={args.dataset} run_name={args.run_name} "
            f"platform_error={platform_error} decision={'PASS' if decision['passed'] else 'BLOCK'}"
        )
    if not platform_ok and not decision["degrade_used"]:
        audit_lines.append(
            f"PLATFORM_FAIL_CLOSED dataset={args.dataset} run_name={args.run_name} error={platform_error}"
        )
    if audit_lines:
        audit(config, audit_lines)

    report = {
        "generated_at": time.time(),
        "dataset": args.dataset,
        "dataset_path": dataset_path,
        "only_l1": args.only_l1,
        "platform_ok": platform_ok,
        "platform_error": platform_error,
        "experiment_url": experiment_url,
        "decision": "PASS" if decision["passed"] else "BLOCK",
        "degrade_used": decision["degrade_used"],
        "reasons": decision["reasons"],
        "l1": {k: v for k, v in l1.items() if k != "results"},
        "layers": decision["layers"],
        "latency": latency_stats,
        "token": token_stats,
        "failures": failures,
        "hitl": hitl_result,
        "duration_s": round(duration, 3),
    }
    os.makedirs(os.path.dirname(args.report), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    eval_report = gate_report_to_eval_report(report)
    os.makedirs(os.path.dirname(EVAL_REPORT_PATH), exist_ok=True)
    with open(EVAL_REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(eval_report, f, ensure_ascii=False, indent=2)

    if not args.only_l1:
        os.makedirs(SNAPSHOT_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        snap_path = os.path.join(SNAPSHOT_DIR, f"report-{stamp}.json")
        with open(snap_path, "w", encoding="utf-8") as f:
            json.dump(eval_report, f, ensure_ascii=False, indent=2)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_summary(decision, experiment_url, duration, failures)

    return 0 if decision["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())