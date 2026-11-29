from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from agentportcore.evaluation.dimensions import LAYER_WEIGHTS


class EvaluationLevel(StrEnum):
    L1_RULE = "l1_rule"
    L2_LLM_JUDGE = "l2_llm_judge"
    L3_HUMAN = "l3_human"


class EvaluationStatus(StrEnum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    REVIEW_REQUIRED = "review_required"


@dataclass
class EvaluationCriterion:
    criterion_id: str
    level: EvaluationLevel
    description: str
    threshold: float | None = None
    judge_model: str | None = None
    rule_checker: Callable[[dict[str, Any]], float] | None = None
    llm_judge_prompt: str | None = None


@dataclass
class EvaluationResult:
    criterion_id: str
    level: EvaluationLevel
    score: float
    status: EvaluationStatus
    message: str = ""
    details: dict[str, Any] = field(default_factory=dict)
    reviewer: str | None = None


@dataclass
class EvaluationSuite:
    suite_id: str
    name: str
    description: str = ""
    criteria: list[EvaluationCriterion] = field(default_factory=list)
    overall_threshold: float = 0.7

    def add_l1_rule(
        self,
        criterion_id: str,
        description: str,
        checker: Callable[[dict[str, Any]], float],
        threshold: float = 1.0,
    ) -> None:
        self.criteria.append(
            EvaluationCriterion(
                criterion_id=criterion_id,
                level=EvaluationLevel.L1_RULE,
                description=description,
                threshold=threshold,
                rule_checker=checker,
            )
        )

    def add_l2_llm_judge(
        self,
        criterion_id: str,
        description: str,
        judge_model: str = "gpt-4o-mini",
        threshold: float = 0.7,
        judge_prompt: str | None = None,
    ) -> None:
        default_prompt = (
            "You are an AI evaluator. Score the following output on a scale of 0.0 to 1.0 "
            "based on the criterion: {description}.\n\n"
            "Output: {output}\n\n"
            'Respond with ONLY a JSON object: {{"score": <float>, "reason": "<brief reason>"}}'
        )
        self.criteria.append(
            EvaluationCriterion(
                criterion_id=criterion_id,
                level=EvaluationLevel.L2_LLM_JUDGE,
                description=description,
                threshold=threshold,
                judge_model=judge_model,
                llm_judge_prompt=judge_prompt or default_prompt,
            )
        )

    def add_l3_human(
        self,
        criterion_id: str,
        description: str,
        threshold: float = 0.8,
    ) -> None:
        self.criteria.append(
            EvaluationCriterion(
                criterion_id=criterion_id,
                level=EvaluationLevel.L3_HUMAN,
                description=description,
                threshold=threshold,
            )
        )

    def evaluate_l1(self, run_output: dict[str, Any]) -> list[EvaluationResult]:
        results: list[EvaluationResult] = []
        for criterion in self.criteria:
            if criterion.level != EvaluationLevel.L1_RULE or criterion.rule_checker is None:
                continue
            try:
                score = criterion.rule_checker(run_output)
                passed = criterion.threshold is None or score >= criterion.threshold
                results.append(
                    EvaluationResult(
                        criterion_id=criterion.criterion_id,
                        level=EvaluationLevel.L1_RULE,
                        score=score,
                        status=EvaluationStatus.PASSED if passed else EvaluationStatus.FAILED,
                        message="" if passed else f"score {score} < threshold {criterion.threshold}",
                    )
                )
            except Exception as exc:
                results.append(
                    EvaluationResult(
                        criterion_id=criterion.criterion_id,
                        level=EvaluationLevel.L1_RULE,
                        score=0.0,
                        status=EvaluationStatus.FAILED,
                        message=f"rule_checker error: {exc}",
                    )
                )
        return results

    async def evaluate_l2(
        self,
        run_output: dict[str, Any],
        llm_gateway: Any = None,
    ) -> list[EvaluationResult]:
        results: list[EvaluationResult] = []
        l2_criteria = [c for c in self.criteria if c.level == EvaluationLevel.L2_LLM_JUDGE]

        if not l2_criteria:
            return results

        if llm_gateway is None:
            for criterion in l2_criteria:
                results.append(
                    EvaluationResult(
                        criterion_id=criterion.criterion_id,
                        level=EvaluationLevel.L2_LLM_JUDGE,
                        score=0.0,
                        status=EvaluationStatus.SKIPPED,
                        message="LLM gateway not available, skipped",
                    )
                )
            return results

        async def _judge_one(criterion: EvaluationCriterion) -> EvaluationResult:
            prompt = criterion.llm_judge_prompt or ""
            output_str = json.dumps(run_output, ensure_ascii=False)[:4000]
            formatted = prompt.replace("{description}", criterion.description).replace("{output}", output_str)
            try:
                raw = await llm_gateway.chat(
                    model=criterion.judge_model,
                    messages=[{"role": "user", "content": formatted}],
                )
                content = raw.content if hasattr(raw, "content") else str(raw)
                content = content.strip()
                if content.startswith("```"):
                    content = content.split("\n", 1)[1].rsplit("```", 1)[0]
                parsed = json.loads(content)
                score = float(parsed.get("score", 0.0))
                score = max(0.0, min(1.0, score))
                reason = parsed.get("reason", "")
                passed = criterion.threshold is None or score >= criterion.threshold
                return EvaluationResult(
                    criterion_id=criterion.criterion_id,
                    level=EvaluationLevel.L2_LLM_JUDGE,
                    score=score,
                    status=EvaluationStatus.PASSED if passed else EvaluationStatus.FAILED,
                    message=reason,
                    details={"raw_response": content[:200]},
                )
            except Exception as exc:
                return EvaluationResult(
                    criterion_id=criterion.criterion_id,
                    level=EvaluationLevel.L2_LLM_JUDGE,
                    score=0.0,
                    status=EvaluationStatus.FAILED,
                    message=f"LLM judge error: {exc}",
                )

        judged = await asyncio.gather(*[_judge_one(c) for c in l2_criteria])
        results.extend(judged)
        return results

    def aggregate(self, results: list[EvaluationResult]) -> float:
        passed_scores = [r.score for r in results if r.status in (EvaluationStatus.PASSED, EvaluationStatus.FAILED)]
        if not passed_scores:
            return 0.0
        return sum(passed_scores) / len(passed_scores)

    def is_overall_pass(self, results: list[EvaluationResult]) -> bool:
        aggregate = self.aggregate(results)
        return aggregate >= self.overall_threshold

    def pending_l3(self) -> list[EvaluationCriterion]:
        return [c for c in self.criteria if c.level == EvaluationLevel.L3_HUMAN]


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
# 向后兼容层：迁移自 three_layer_eval.py
# 统一为单一 evaluation 包实现源（依赖倒置：不再反向 import engine）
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


class _LegacyEvalEngine:
    """在线运行时评审主路径的实现（engine port intervention 调用方）。

    自包含 L1 规则判定（exact_match）+ L2 LLM-judge（注入 verifier）+ 全局状态管理
    + 三层加权聚合，结果经 ``emit_dimension_score`` 镜像到 Langfuse。

    注意：本类不委托 EvaluationSuite；两者是并存的两条入口——
    EvaluationSuite 服务于 ``/evaluations/run`` HTTP API（无状态、调用方注入规则、
    不发射 Langfuse），本类服务于 engine 在线主路径。架构边界见 docs/EVALUATION.md。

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
        self._eval_l1_enabled = eval_l1_enabled
        self._eval_l2_enabled = eval_l2_enabled
        self._l2_verifier: L2Verifier | None = None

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

    def register_rule(self, category: str, patterns: list[str]) -> None:
        self._rule_overrides[category] = patterns

    def _mirror_eval_results_to_langfuse(self, run_id: str, results: list[JudgeEvalResult]) -> None:
        """best-effort 把评测结果镜像发射到 Langfuse trace（未配置/失败均静默降级）。"""
        try:
            from agentportcore.evaluation import langfuse_client

            if not langfuse_client.langfuse_configured():
                return
            for r in results:
                langfuse_client.emit_run_score(
                    run_id=run_id,
                    name="quality",
                    value=float(r.quality_score),
                    metadata={
                        "level": r.level.value,
                        "passed": r.passed,
                        "judge_mode": r.judge_mode,
                        "sample_id": run_id,
                    },
                )
                for dim, val in (r.dimensions or {}).items():
                    try:
                        langfuse_client.emit_dimension_score(
                            run_id=run_id,
                            slug=dim,
                            value=float(val),
                            level=r.level.value,
                            sample_id=run_id,
                        )
                    except (TypeError, ValueError):
                        continue
        except Exception as exc:  # noqa: BLE001 - 镜像发射绝不阻断主评测流程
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

        self._run_evaluations.setdefault(run_id, []).extend(results)
        self._mirror_eval_results_to_langfuse(run_id, results)
        return results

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


eval_engine = _LegacyEvalEngine()

ThreeLayerEvalEngine = _LegacyEvalEngine

__all__ = [
    "EvalLevel",
    "EvaluationCriterion",
    "EvaluationLevel",
    "EvaluationResult",
    "EvaluationStatus",
    "EvaluationSuite",
    "HumanReviewQueue",
    "HumanReviewTicket",
    "JudgeEvalResult",
    "L1_EXACT_MATCH_RULES",
    "ThreeLayerEvalEngine",
    "eval_engine",
]

_logger = logging.getLogger(__name__)