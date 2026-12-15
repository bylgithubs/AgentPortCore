from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from agentportcore.evaluation.dimensions import LAYER_WEIGHTS, normalize_online_dimension

# 进程内保留的 run 级评测结果 / 已自动镜像标记上限，对齐 engine 侧
# MetricsCollector.MAX_IN_MEMORY_RUN_METRICS / OTelTracer.MAX_IN_MEMORY_TRACES 的
# 2000 量级；手动 evaluate_run 与 L3 HITL 结果只写不清理会无界累积，超出后按插入
# 顺序淘汰最旧 run，避免长期运行内存泄漏。
MAX_IN_MEMORY_RUN_EVALUATIONS = 2000


@dataclass
class HumanReviewTicket:
    ticket_id: str
    run_id: str
    suite_id: str
    criterion_id: str
    description: str
    run_output: dict[str, Any]
    created_at: float = field(default_factory=time.time)
    assigned_to: str | None = None
    score: float | None = None
    comment: str | None = None
    status: str = "pending"

    @property
    def is_resolved(self) -> bool:
        return self.status in ("resolved", "rejected", "skipped")


class HumanReviewQueue:
    """L3 人工评审队列。

    生产级实现应对接 PostgreSQL + 通知系统；当前提供内存实现
    以及完整的接口契约，确保切换到 Postgres 仅需替换存储层。
    """

    def __init__(self) -> None:
        self._tickets: dict[str, HumanReviewTicket] = {}
        self._reviewer_pool: list[str] = ["reviewer_a", "reviewer_b", "reviewer_c"]
        self._rr_index: int = 0

    def set_reviewer_pool(self, reviewers: list[str]) -> None:
        self._reviewer_pool = list(reviewers)
        self._rr_index = 0

    def auto_assign_round_robin(self, ticket_id: str) -> str | None:
        ticket = self._tickets.get(ticket_id)
        if ticket is None or ticket.status != "pending" or not self._reviewer_pool:
            return None
        reviewer = self._reviewer_pool[self._rr_index % len(self._reviewer_pool)]
        self._rr_index += 1
        ticket.assigned_to = reviewer
        return reviewer

    def auto_assign_all_pending(self) -> dict[str, str]:
        result: dict[str, str] = {}
        pending = self.list_pending(limit=500)
        for ticket in pending:
            if not ticket.assigned_to:
                reviewer = self.auto_assign_round_robin(ticket.ticket_id)
                if reviewer:
                    result[ticket.ticket_id] = reviewer
        return result

    def submit(
        self,
        run_id: str,
        suite_id: str,
        criterion_id: str,
        description: str,
        run_output: dict[str, Any],
    ) -> HumanReviewTicket:
        ticket_id = uuid.uuid4().hex[:12]
        ticket = HumanReviewTicket(
            ticket_id=ticket_id,
            run_id=run_id,
            suite_id=suite_id,
            criterion_id=criterion_id,
            description=description,
            run_output=run_output,
        )
        self._tickets[ticket_id] = ticket
        return ticket

    def list_pending(self, limit: int = 50, assigned_to: str | None = None) -> list[HumanReviewTicket]:
        tickets = [t for t in self._tickets.values() if t.status == "pending"]
        if assigned_to:
            tickets = [t for t in tickets if t.assigned_to == assigned_to]
        tickets.sort(key=lambda t: t.created_at)
        return tickets[:limit]

    def get(self, ticket_id: str) -> HumanReviewTicket | None:
        return self._tickets.get(ticket_id)

    def assign(self, ticket_id: str, reviewer: str) -> bool:
        ticket = self._tickets.get(ticket_id)
        if ticket is None or ticket.status != "pending":
            return False
        ticket.assigned_to = reviewer
        return True

    def resolve(self, ticket_id: str, score: float, comment: str | None = None, reviewer: str | None = None) -> bool:
        ticket = self._tickets.get(ticket_id)
        if ticket is None:
            return False
        ticket.score = max(0.0, min(1.0, score))
        ticket.comment = comment
        if reviewer:
            ticket.assigned_to = reviewer
        ticket.status = "resolved"
        return True

    def reject(self, ticket_id: str, comment: str | None = None) -> bool:
        ticket = self._tickets.get(ticket_id)
        if ticket is None:
            return False
        ticket.status = "rejected"
        ticket.comment = comment
        return True

    def stats(self) -> dict[str, int]:
        pending = sum(1 for t in self._tickets.values() if t.status == "pending")
        resolved = sum(1 for t in self._tickets.values() if t.status == "resolved")
        rejected = sum(1 for t in self._tickets.values() if t.status == "rejected")
        return {"pending": pending, "resolved": resolved, "rejected": rejected, "total": len(self._tickets)}


# ═══════════════════════════════════════════════════════════
# 在线评测主路径（原 three_layer_eval.py 收敛至此）
# 统一为单一 evaluation 包实现源（依赖倒置：不反向 import engine）
# ═══════════════════════════════════════════════════════════


class _NullLogger:
    def info(self, *args: Any, **kwargs: Any) -> None:
        pass

    def warning(self, *args: Any, **kwargs: Any) -> None:
        pass

    def error(self, *args: Any, **kwargs: Any) -> None:
        pass

    def debug(self, *args: Any, **kwargs: Any) -> None:
        pass


class EvalLevel(StrEnum):
    L1_RULE_BASED = "L1"
    L2_LLM_JUDGE = "L2"
    L3_HITL_REVIEW = "L3"


@dataclass
class JudgeEvalResult:
    run_id: str
    level: EvalLevel
    passed: bool
    quality_score: float
    dimensions: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    evaluated_at: float = field(default_factory=time.time)
    judge_mode: str = "rule_based"
    span_scores: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "level": self.level.value,
            "passed": self.passed,
            "quality_score": self.quality_score,
            "dimensions": self.dimensions,
            "notes": self.notes,
            "evaluated_at": self.evaluated_at,
            "judge_mode": self.judge_mode,
            "span_scores": self.span_scores,
        }


L1_EXACT_MATCH_RULES: dict[str, list[str] | int] = {
    "code": ["```python", "```javascript", "```bash", "```shell"],
    "has_answer": ["result", "total", "summary", "结论", "建议", "output", "here is"],
    "no_refusal": [
        "cannot help",
        "unable to",
        "not possible",
        "i cannot",
        "我无法",
        "我不能",
        "做不到",
        "不可能",
    ],
    "min_length_chars": 50,
}


L2Verifier = Callable[..., Awaitable[Any]]


class OnlineEvalEngine:
    """在线运行时评审主路径的实现（engine port intervention 调用方）。

    自包含 L1 规则判定（exact_match）+ L2 LLM-judge（注入 verifier）+ 全局状态管理
    + 三层加权聚合，结果经 ``emit_dimension_score`` 镜像到 Langfuse。

    本类是评测的唯一在线入口：原 ``/evaluations/run`` HTTP API 及其 EvaluationSuite
    实现已收敛移除（无调用方、且不入 Langfuse，违反 A1 单一事实来源），所有在线评测
    统一走本主路径。架构边界见 docs/EVALUATION.md。

    依赖倒置：L2 verifier 与 logger 通过 setter 注入，evaluation 包不反向依赖 engine。
    engine 在启动时调用 ``eval_engine.set_l2_verifier(...)`` 注入真实 run_verifier。
    """

    def __init__(
        self,
        *,
        eval_l1_enabled: bool = True,
        eval_l2_enabled: bool = True,
    ) -> None:
        self._logger: Any = _NullLogger()
        self._rule_overrides: dict[str, list[str]] = {}
        self._run_evaluations: dict[str, list[JudgeEvalResult]] = {}
        # 已被在线自动评测（evaluate_run_otel）镜像到 Langfuse 的 run_id 集合
        # （用保序 dict 当有序集合，便于超限时按插入顺序淘汰最旧）。
        self._otel_mirrored_runs: dict[str, None] = {}
        self._eval_l1_enabled = eval_l1_enabled
        self._eval_l2_enabled = eval_l2_enabled
        self._l2_verifier: L2Verifier | None = None
        self._adapter_raw_collector: Callable[[str], dict[str, dict[str, Any]]] | None = None

    def _evict_old_run_evaluations(self) -> None:
        # 按插入顺序（dict 保序）淘汰最旧 run 的评测结果，避免无界累积。
        while len(self._run_evaluations) > MAX_IN_MEMORY_RUN_EVALUATIONS:
            oldest = next(iter(self._run_evaluations))
            self._run_evaluations.pop(oldest, None)

    def _mark_otel_mirrored(self, run_id: str) -> None:
        # 标记 run 已被在线自动评测镜像过（供 evaluate_run 去重，避免重复发射
        # adapter 维度分到 Langfuse）；自身同样受容量上限约束。
        self._otel_mirrored_runs[run_id] = None
        while len(self._otel_mirrored_runs) > MAX_IN_MEMORY_RUN_EVALUATIONS:
            oldest = next(iter(self._otel_mirrored_runs))
            self._otel_mirrored_runs.pop(oldest, None)

    @property
    def _weights(self) -> dict[EvalLevel, float]:
        return {
            EvalLevel.L1_RULE_BASED: LAYER_WEIGHTS["l1"],
            EvalLevel.L2_LLM_JUDGE: LAYER_WEIGHTS["l2"],
            EvalLevel.L3_HITL_REVIEW: LAYER_WEIGHTS["l3"],
        }

    def set_logger(self, logger: Any) -> None:
        self._logger = logger

    def set_l2_verifier(self, verifier: L2Verifier | None) -> None:
        """注入 L2 LLM-judge 实现（engine 侧的 run_verifier.verify）。"""
        self._l2_verifier = verifier

    def set_adapter_raw_collector(
        self, collector: Callable[[str], dict[str, dict[str, Any]]] | None
    ) -> None:
        """注入 adapter 维度原始数据取数器（engine 侧按 run_id 采集 trace/metrics）。

        取数器返回 ``{slug: raw_dict}``；仅包含有可用数据源的维度，缺失维度由
        评分端跳过。未注入时在线评测不产出 adapter 维度分（向后兼容）。
        """
        self._adapter_raw_collector = collector

    def register_rule(self, category: str, patterns: list[str]) -> None:
        self._rule_overrides[category] = patterns

    def _mirror_eval_results_to_langfuse(self, run_id: str, results: list[JudgeEvalResult]) -> None:
        """best-effort 把评测结果镜像发射到 Langfuse trace（未配置/失败均静默降级）。"""
        try:
            from agentportcore.evaluation import langfuse_client

            if not langfuse_client.langfuse_configured():
                return
            for r in results:
                # A1 单一事实来源：在线微维度（completeness/correctness/...）先归一化
                # 到 SSoT 17 维 slug 再发射；同一 SSoT 维命中多个微维度时取均值，避免
                # 同一 trace 同维产生重复 score。无 SSoT 对应的微检查（length/
                # code_blocks/has_answer/no_refusal/human_score 等）仅随 quality 元数据
                # dimensions_raw 保留，不污染维度分命名空间。
                grouped: dict[str, list[float]] = {}
                raw_dimensions: dict[str, float] = {}
                for dim, val in (r.dimensions or {}).items():
                    if not isinstance(val, (int, float)):
                        continue
                    raw_dimensions[dim] = round(float(val), 3)
                    normalized = normalize_online_dimension(dim)
                    if normalized is None:
                        continue
                    grouped.setdefault(normalized, []).append(float(val))
                quality_metadata: dict[str, Any] = {
                    "level": r.level.value,
                    "passed": r.passed,
                    "judge_mode": r.judge_mode,
                    "sample_id": run_id,
                }
                if raw_dimensions:
                    quality_metadata["dimensions_raw"] = raw_dimensions
                langfuse_client.emit_run_score(
                    run_id=run_id,
                    name="quality",
                    value=float(r.quality_score),
                    metadata=quality_metadata,
                )
                for slug, values in grouped.items():
                    try:
                        langfuse_client.emit_dimension_score(
                            run_id=run_id,
                            slug=slug,
                            value=sum(values) / len(values),
                            level=r.level.value,
                            sample_id=run_id,
                        )
                    except (TypeError, ValueError):
                        continue
        except Exception as exc:
            self._logger.debug("langfuse mirror failed: %s", exc)

    async def evaluate_run(
        self,
        *,
        run_id: str,
        query: str,
        result: str,
        step_traces: list[dict[str, Any]] | None = None,
        complexity: str = "L3",
    ) -> list[JudgeEvalResult]:
        results: list[JudgeEvalResult] = []

        if self._eval_l1_enabled:
            l1 = self._l1_rule_based(run_id, query, result)
            results.append(l1)

        if self._eval_l2_enabled and complexity in ("L3", "L4"):
            try:
                l2 = await self._l2_llm_judge(run_id, query, result, step_traces)
                results.append(l2)
            except Exception as exc:
                self._logger.warning(f"L2 eval failed: {exc}")

        adapter_result = self._evaluate_adapter_dimensions(run_id)
        if adapter_result is not None:
            results.append(adapter_result)

        self._run_evaluations.setdefault(run_id, []).extend(results)
        self._evict_old_run_evaluations()

        # 已被在线自动评测（evaluate_run_otel）镜像过的 run，不再重复发射 adapter
        # 维度分到 Langfuse（单一事实来源去重，避免同一 run 同维度产生重复 score）；
        # L1/L2 结果仍正常镜像，内存缓存也保留 adapter_result 以供 API 查询聚合分。
        mirror_results = results
        if run_id in self._otel_mirrored_runs and adapter_result is not None:
            mirror_results = [r for r in results if r is not adapter_result]
        self._mirror_eval_results_to_langfuse(run_id, mirror_results)
        return results

    def evaluate_run_otel(self, run_id: str) -> JudgeEvalResult | None:
        """在线自动闭环：仅对 OTel 取数的 adapter 维度评分并 best-effort 镜像到 Langfuse。

        由 run_executor 在 run 结束（RunTraceContext 退出、run 根 span 已 end）后调用，
        覆盖 auditability/latency/token_cost 三个确定性维度。不触发 L1 规则 / L2
        LLM-judge（L2 按 docs/EVALUATION.md 为夜间非阻塞）。取数器未注入或无数据时
        返回 None（best-effort 降级）。结果仅镜像到 Langfuse（单一事实来源），不写入
        内存缓存，避免与手动 evaluate_run 重复存储。
        """
        result = self._evaluate_adapter_dimensions(run_id)
        if result is not None:
            self._mirror_eval_results_to_langfuse(run_id, [result])
            self._mark_otel_mirrored(run_id)
        return result

    def _evaluate_adapter_dimensions(self, run_id: str) -> JudgeEvalResult | None:
        """对 OTel 取数的 adapter 维度（auditability/latency/token_cost）评分。

        经注入的取数器采集 ``adapter_raw``，逐维走 ``score_adapter_dimension``
        归一化；结果以 L2 层 ``JudgeEvalResult`` 承载，dimensions 经现有
        ``_mirror_eval_results_to_langfuse`` 落库（单一事实来源，不新增发射路径）。
        取数器未注入、无数据或全部失败时返回 None（best-effort 降级）。
        """
        if self._adapter_raw_collector is None:
            return None
        try:
            adapter_raw = self._adapter_raw_collector(run_id) or {}
        except Exception as exc:  # noqa: BLE001
            self._logger.debug("adapter_raw collect failed: %s", exc)
            return None
        if not adapter_raw:
            return None

        from agentportcore.evaluation.metrics.official_runner import score_adapter_dimension

        dimensions: dict[str, float] = {}
        notes: list[str] = []
        for slug, raw in adapter_raw.items():
            try:
                ds = score_adapter_dimension(slug, raw)
            except Exception as exc:  # noqa: BLE001
                notes.append(f"{slug}: adapter skipped ({exc})")
                continue
            if ds.score is not None:
                dimensions[slug] = round(float(ds.score), 3)
        if not dimensions:
            return None
        avg = round(sum(dimensions.values()) / len(dimensions), 3)
        return JudgeEvalResult(
            run_id=run_id,
            level=EvalLevel.L2_LLM_JUDGE,
            passed=avg >= 0.6,
            quality_score=avg,
            dimensions=dimensions,
            notes=notes,
            judge_mode="otel_adapter",
        )

    def _l1_rule_based(self, run_id: str, query: str, result: str) -> JudgeEvalResult:
        rules: dict[str, Any] = {**L1_EXACT_MATCH_RULES, **self._rule_overrides}
        notes: list[str] = []
        dimensions: dict[str, float] = {}

        lowered = result.lower()
        total_score = 0.0
        checks = 0

        min_len = rules.get("min_length_chars", 50)
        if len(result) >= min_len:
            dimensions["length"] = 1.0
            total_score += 1.0
        else:
            dimensions["length"] = 0.3
            notes.append(f"output too short ({len(result)}/{min_len})")
        checks += 1

        code_patterns = rules.get("code", [])
        has_code = any(isinstance(p, str) and p in lowered for p in code_patterns)
        dimensions["code_blocks"] = 1.0 if has_code else 0.6
        total_score += dimensions["code_blocks"]
        checks += 1

        answer_patterns = rules.get("has_answer", [])
        has_answer = any(isinstance(p, str) and p in lowered for p in answer_patterns)
        dimensions["has_answer"] = 1.0 if has_answer else 0.5
        total_score += dimensions["has_answer"]
        checks += 1

        refusal_patterns = rules.get("no_refusal", [])
        has_refusal = any(isinstance(p, str) and p in lowered for p in refusal_patterns)
        dimensions["no_refusal"] = 0.0 if has_refusal else 1.0
        if has_refusal:
            notes.append("agent refused to answer")
        total_score += dimensions["no_refusal"]
        checks += 1

        score = total_score / checks if checks > 0 else 0.5
        passed = score >= 0.6

        return JudgeEvalResult(
            run_id=run_id,
            level=EvalLevel.L1_RULE_BASED,
            passed=passed,
            quality_score=round(score, 3),
            dimensions={k: round(v, 3) for k, v in dimensions.items()},
            notes=notes,
            judge_mode="rule_based_exact_match",
        )

    async def _l2_llm_judge(
        self,
        run_id: str,
        query: str,
        result: str,
        step_traces: list[dict[str, Any]] | None = None,
    ) -> JudgeEvalResult:
        if self._l2_verifier is None:
            return JudgeEvalResult(
                run_id=run_id,
                level=EvalLevel.L2_LLM_JUDGE,
                passed=True,
                quality_score=0.5,
                dimensions={},
                notes=["l2 verifier not injected; skipped"],
                judge_mode="l2_unavailable",
            )

        verdict = await self._l2_verifier(
            run_id=run_id,
            query=query,
            result=result,
            step_traces=step_traces,
        )

        span_scores: list[dict[str, Any]] = []
        if step_traces:
            span_scores = [
                {
                    "step_type": s.get("step_type"),
                    "latency_ms": s.get("latency_ms"),
                    "quality_hint": 0.7 if s.get("success", True) else 0.2,
                }
                for s in step_traces[-10:]
            ]

        return JudgeEvalResult(
            run_id=run_id,
            level=EvalLevel.L2_LLM_JUDGE,
            passed=getattr(verdict, "passed", True),
            quality_score=getattr(verdict, "quality_score", 0.5),
            dimensions=getattr(verdict, "dimensions", {}) or {},
            notes=getattr(verdict, "notes", []) or [],
            judge_mode=getattr(verdict, "mode_used", "llm_judge"),
            span_scores=span_scores,
        )

    def submit_l3_human_review(
        self,
        *,
        run_id: str,
        reviewer_id: str,
        passed: bool,
        quality_score: float,
        notes: list[str] | None = None,
        dimension_scores: dict[str, float] | None = None,
    ) -> JudgeEvalResult:
        result = JudgeEvalResult(
            run_id=run_id,
            level=EvalLevel.L3_HITL_REVIEW,
            passed=passed,
            quality_score=quality_score,
            dimensions=dimension_scores or {"human_score": quality_score},
            notes=notes or [],
            judge_mode=f"human_review@{reviewer_id}",
        )
        self._run_evaluations.setdefault(run_id, []).append(result)
        self._evict_old_run_evaluations()
        self._mirror_eval_results_to_langfuse(run_id, [result])
        try:
            self._logger.info(f"L3 HITL review submitted: run={run_id} reviewer={reviewer_id} score={quality_score}")
        except Exception:
            pass
        return result

    def get_run_evaluations(self, run_id: str) -> list[dict[str, Any]]:
        return [r.to_dict() for r in self._run_evaluations.get(run_id, [])]

    def get_aggregate_score(self, run_id: str) -> float:
        evals = self._run_evaluations.get(run_id, [])
        if not evals:
            return 0.5
        weights = self._weights
        total_weight = 0.0
        weighted_sum = 0.0
        for e in evals:
            w = weights.get(e.level, 0.2)
            weighted_sum += e.quality_score * w
            total_weight += w
        return round(weighted_sum / total_weight, 3) if total_weight > 0 else 0.5

    def snapshot(self) -> dict[str, Any]:
        by_level: dict[str, int] = {}
        for evals in self._run_evaluations.values():
            for e in evals:
                key = e.level.value
                by_level[key] = by_level.get(key, 0) + 1
        total_runs = len(self._run_evaluations)
        total_evals = sum(len(v) for v in self._run_evaluations.values())
        avg_score = 0.0
        if total_evals > 0:
            all_scores = [e.quality_score for evs in self._run_evaluations.values() for e in evs]
            avg_score = round(sum(all_scores) / len(all_scores), 3)
        return {
            "total_runs_evaluated": total_runs,
            "total_evaluated_runs": total_runs,
            "total_evaluations": total_evals,
            "by_level": by_level,
            "evaluations_by_level": by_level,
            "avg_quality_score": avg_score,
        }


eval_engine = OnlineEvalEngine()

__all__ = [
    "L1_EXACT_MATCH_RULES",
    "EvalLevel",
    "HumanReviewQueue",
    "HumanReviewTicket",
    "JudgeEvalResult",
    "eval_engine",
]