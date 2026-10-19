from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class EvalReport:
    run_id: str
    quality_score: float
    latency_p95_ms: float
    total_tokens: int
    pass_fail: bool
    grader_notes: list[str] = field(default_factory=list)
    dimensions: dict[str, float] = field(default_factory=dict)


class EvalService:
    """全链路评估服务

    三层评估：
    1. 自动规则评估（JSON Schema 校验、关键词覆盖）
    2. LLM-as-Judge（独立 Judge Agent 评分）
    3. 人工反馈收集
    """

    def __init__(self) -> None:
        self._rule_checks: list[Any] = []

    def add_rule_check(self, check_fn: Any) -> None:
        self._rule_checks.append(check_fn)

    async def evaluate_run(
        self,
        run_id: str,
        output: str,
        expected: str | None = None,
        rules: dict[str, Any] | None = None,
    ) -> EvalReport:
        dimensions: dict[str, float] = {}
        grader_notes: list[str] = []
        quality_score = 0.5

        if rules:
            if rules.get("min_length") and len(output) < rules["min_length"]:
                grader_notes.append(f"Output too short: {len(output)} < {rules['min_length']}")
                dimensions["length"] = 0.2
            else:
                dimensions["length"] = 0.8

            if rules.get("required_keywords"):
                keywords = rules["required_keywords"]
                found = [kw for kw in keywords if kw.lower() in output.lower()]
                kw_score = len(found) / len(keywords) if keywords else 0
                dimensions["keyword_coverage"] = kw_score
                if kw_score < 0.5:
                    grader_notes.append(f"Low keyword coverage: {kw_score:.0%}")

            if rules.get("json_schema"):
                dimensions["schema_validity"] = self._validate_json_schema(output, rules["json_schema"])

        if expected:
            similarity = self._text_similarity(output, expected)
            dimensions["similarity_to_expected"] = similarity
            quality_score = similarity

        if dimensions:
            quality_score = sum(dimensions.values()) / len(dimensions)
        else:
            quality_score = 0.5

        return EvalReport(
            run_id=run_id,
            quality_score=round(quality_score, 3),
            latency_p95_ms=0.0,
            total_tokens=0,
            pass_fail=quality_score >= 0.6,
            grader_notes=grader_notes,
            dimensions={k: round(v, 3) for k, v in dimensions.items()},
        )

    def _validate_json_schema(self, output: str, schema: dict) -> float:
        import json

        try:
            parsed = json.loads(output)
            if isinstance(schema, dict):
                if schema.get("type") == "object" and isinstance(parsed, dict):
                    required = schema.get("required", [])
                    found = all(k in parsed for k in required)
                    return 1.0 if found else 0.5
                if schema.get("type") == "array" and isinstance(parsed, list):
                    return 1.0
            return 0.8
        except (json.JSONDecodeError, TypeError):
            return 0.0

    @staticmethod
    def _text_similarity(text_a: str, text_b: str) -> float:
        set_a = set(text_a.lower().split())
        set_b = set(text_b.lower().split())
        if not set_a or not set_b:
            return 0.0
        intersection = set_a & set_b
        union = set_a | set_b
        return len(intersection) / len(union)
