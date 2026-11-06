from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from loguru import logger

from agentportcore.engine.planning.llm_gateway import llm_gateway


ClarityLevel = Literal["clear", "ambiguous", "too_vague"]


@dataclass
class QueryClarityAssessment:
    level: ClarityLevel
    score: float = 0.0
    missing_info: list[str] | None = None
    suggested_questions: list[str] | None = None
    clarified_query: str | None = None


_AMBIGUITY_SIGNALS: list[re.Pattern] = [
    re.compile(r"(随便|都行|怎样都可以|whatever|whatever works)", re.IGNORECASE),
    re.compile(r"(帮我看看|帮我分析一下|看看是什么情况)"),
    re.compile(r"(大概|差不多|可能|也许|或许)"),
    re.compile(r"(一些|某个|某种|某些)"),
    re.compile(r"(怎么弄|怎么办|how\s+to)", re.IGNORECASE),
]

_VAGUE_QUERY_THRESHOLD = 15


class QueryClarityDetector:
    """模糊需求检测 — 在规划前检测 query 清晰度.

    三级分类:
      clear       → 直接进入规划 (score >= 0.8)
      ambiguous   → 注入LLM澄清补充, 不需要用户交互 (0.5 <= score < 0.8)
      too_vague   → 触发追问, 返回 suggested_questions 供上游询问用户 (score < 0.5)

    策略:
      - 先走启发式 (字符数 + 歧义关键词) 快速判断
      - 模糊/太短 query 再走 LLM 精细化分析
      - LLM 失败 fallback 到启发式
    """

    MIN_CLEAR_SCORE = 0.8
    MIN_AMBIGUOUS_SCORE = 0.5

    def detect(self, query: str) -> QueryClarityAssessment:
        if not query or not query.strip():
            return QueryClarityAssessment(
                level="too_vague",
                score=0.0,
                missing_info=["空query"],
                suggested_questions=["请告诉我你需要什么帮助？"],
            )

        heuristic = self._heuristic_score(query)
        if heuristic.score >= self.MIN_CLEAR_SCORE:
            return heuristic
        if heuristic.score < self.MIN_AMBIGUOUS_SCORE:
            return heuristic

        return heuristic

    async def detect_async(self, query: str) -> QueryClarityAssessment:
        heuristic = self.detect(query)
        if heuristic.level in ("clear", "too_vague"):
            return heuristic

        try:
            llm = llm_gateway.get_chat_model(temperature=0.1, max_tokens=300)
            prompt = (
                "分析以下用户query的清晰度. 判断是否存在关键信息缺失.\n\n"
                f"Query: {query}\n\n"
                "严格输出 JSON:\n"
                "{\n"
                '  "level": "clear|ambiguous|too_vague",\n'
                '  "score": 0.85,\n'
                '  "missing_info": ["缺失的具体信息项"],\n'
                '  "suggested_questions": ["建议追问用户的问题, 最多3个"],\n'
                '  "clarified_query": "如果可以自主补全信息后的优化query, 不行则null"\n'
                "}"
            )
            resp = await llm.ainvoke([
                {"role": "system", "content": "你是需求清晰度检测工具. 只输出JSON."},
                {"role": "user", "content": prompt},
            ])
            text = resp.content if hasattr(resp, "content") else str(resp)
            parsed = self._parse_json(text)
            level = parsed.get("level") or heuristic.level
            score = float(parsed.get("score", heuristic.score))
            missing = parsed.get("missing_info") or heuristic.missing_info
            questions = parsed.get("suggested_questions") or heuristic.suggested_questions
            clarified = parsed.get("clarified_query") or heuristic.clarified_query

            if level not in ("clear", "ambiguous", "too_vague"):
                level = heuristic.level
            if score >= self.MIN_CLEAR_SCORE:
                level = "clear"
            elif score >= self.MIN_AMBIGUOUS_SCORE:
                level = "ambiguous"
            else:
                level = "too_vague"

            return QueryClarityAssessment(
                level=level,
                score=score,
                missing_info=missing,
                suggested_questions=questions,
                clarified_query=clarified,
            )
        except Exception as exc:
            logger.warning(f"[ClarityDetector] LLM detect failed: {exc}, using heuristic")
            return heuristic

    def _heuristic_score(self, query: str) -> QueryClarityAssessment:
        text = query.strip()
        char_len = len(text)
        en_word_count = len(re.findall(r"[a-zA-Z0-9_]+", text))
        cn_char_count = len(re.findall(r"[\u4e00-\u9fff]", text))
        effective_word_count = en_word_count + max(cn_char_count // 2, 0)

        ambiguity_count = 0
        matched_signals: list[str] = []
        for pat in _AMBIGUITY_SIGNALS:
            if pat.search(text):
                ambiguity_count += 1
                matched_signals.append(pat.pattern)

        score = 1.0
        if char_len < _VAGUE_QUERY_THRESHOLD:
            score -= 0.5
        elif char_len < 30:
            score -= 0.15

        if ambiguity_count >= 2:
            score -= 0.3
        elif ambiguity_count == 1:
            score -= 0.15

        score = max(0.0, min(1.0, score))

        too_short = char_len < _VAGUE_QUERY_THRESHOLD or effective_word_count < 3
        has_ambiguity = ambiguity_count >= 1

        if too_short:
            level: ClarityLevel = "too_vague"
        elif has_ambiguity:
            level = "ambiguous"
        else:
            level = "clear"

        missing: list[str] = []
        questions: list[str] = []
        if level == "too_vague":
            missing.append("query过短或无实质内容")
            questions.append("能再详细描述一下你的需求吗？比如具体要做什么、期望的结果是什么？")
        elif level == "ambiguous":
            if ambiguity_count > 0:
                missing.append(f"存在模糊表达: {matched_signals}")
                questions.append("能具体说说你期望的结果是什么样的吗？有什么具体的约束条件吗？")

        return QueryClarityAssessment(
            level=level,
            score=score,
            missing_info=missing or None,
            suggested_questions=questions or None,
        )

    def _parse_json(self, text: str) -> dict[str, Any]:
        import json as _json
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = lines[1:] if lines[0].startswith("```") else lines
            lines = lines[:-1] if lines[-1].strip() == "```" else lines
            text = "\n".join(lines).strip()
        try:
            return _json.loads(text)
        except Exception:
            m = re.search(r"\{[\s\S]*\}", text)
            if m:
                try:
                    return _json.loads(m.group(0))
                except Exception:
                    pass
        return {}


_IMPLICIT_CONSTRAINT_KEYWORDS: dict[str, list[str]] = {
    "compliance": ["合规", "审计", "脱敏", "隐私", "GDPR", "SOC2"],
    "permission": ["权限", "授权", "访问控制", "RBAC", "审批"],
    "business": ["SLA", "KPI", "预算", "deadline", "截止"],
}


@dataclass
class ClarificationControl:
    """澄清控制 — 轮次≤max_rounds, 每轮≤max_questions_per_round.

    convergence_strategy=best_effort: 达max_rounds后按最佳理解继续, 不无限澄清.
    """
    max_rounds: int = 2
    max_questions_per_round: int = 3
    clarity_threshold: float = 0.6
    convergence_strategy: str = "best_effort"

    def can_clarify(self, current_round: int) -> bool:
        return current_round < self.max_rounds

    def limit_questions(self, questions: list[str] | None) -> list[str] | None:
        if not questions:
            return questions
        return questions[: self.max_questions_per_round]

    def extract_implicit_constraints(self, query: str) -> list[str]:
        constraints: list[str] = []
        lower = query.lower()
        for category, keywords in _IMPLICIT_CONSTRAINT_KEYWORDS.items():
            for kw in keywords:
                if kw.lower() in lower:
                    constraints.append(f"{category}:{kw}")
                    break
        return constraints

    def check_question_quality(self, question: str) -> bool:
        if not question or len(question.strip()) < 5:
            return False
        if question.endswith("?") or question.endswith("？"):
            return True
        return True

    def check_question_redundancy(self, new_questions: list[str], asked: set[str]) -> list[str]:
        result = []
        for q in new_questions:
            q_lower = q.lower().strip()
            if any(q_lower in a.lower() or a.lower() in q_lower for a in asked):
                continue
            result.append(q)
        return result