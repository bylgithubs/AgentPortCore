from __future__ import annotations

import re
from dataclasses import dataclass

from agentportcore.engine.domain.value_objects.agent_capability import ComplexityLevel


@dataclass
class ComplexityAssessment:
    level: ComplexityLevel
    confidence: float
    reason: str
    estimated_subtasks: int

    @property
    def need_verification(self) -> bool:
        return self.level.need_verification


_KEYWORD_WEIGHTS: dict[str, list[str]] = {
    "planning": [
        "plan",
        "规划",
        "设计",
        "architecture",
        "架构",
        "strategy",
        "策略",
        "方案",
        "roadmap",
        "蓝图",
        "orchestrate",
        "编排",
    ],
    "multi_step": [
        "步骤",
        "step",
        "流程",
        "pipeline",
        "workflow",
        "流程",
        "然后",
        "再",
        "接下来",
        "first.*then",
        "先.*后",
    ],
    "research": [
        "research",
        "研究",
        "调查",
        "调研",
        "分析报告",
        "comparison",
        "对比",
        "比较",
        "benchmark",
    ],
    "code": [
        "code",
        "代码",
        "实现",
        "implement",
        "debug",
        "调试",
        "refactor",
        "重构",
        "function",
        "函数",
        "class",
        "类",
    ],
    "data": [
        "data",
        "数据",
        "分析",
        "analyze",
        "visualize",
        "可视化",
        "chart",
        "图表",
        "csv",
        "excel",
        "spreadsheet",
    ],
    "verification": [
        "verify",
        "验证",
        "check",
        "检查",
        "review",
        "审查",
        "audit",
        "审计",
        "validate",
        "校验",
    ],
    "creativity": [
        "creative",
        "创意",
        "brainstorm",
        "头脑风暴",
        "ideate",
        "write",
        "写",
        "draft",
        "草稿",
        "compose",
    ],
}

_COMPLEXITY_KEYWORDS: dict[ComplexityLevel, list[str]] = {
    ComplexityLevel.L1_SIMPLE: [
        r"^\s*(what|who|when|where|how)\s+(is|are|do|does|can)\s",
        r"^\s*(请|帮我|请帮我)\s*(问|查|找|搜索)",
    ],
    ComplexityLevel.L2_MODERATE: [
        r"(compare|对比|比较|benchmark)",
        r"(explain.*vs|分析.*与.*的区别)",
        r"(how.*works|.*是如何.*工作的)",
    ],
    ComplexityLevel.L3_COMPLEX: [
        r"(plan|规划|设计|architecture|架构)",
        r"(research.*and.*analyze|研究.*并.*分析)",
        r"(step.*by.*step|分.*步骤)",
        r"(first.*then.*finally|首先.*然后.*最后)",
    ],
    ComplexityLevel.L4_ADVANCED: [
        r"(orchestrate|编排|multi.*agent|多.*agent)",
        r"(end.*to.*end|端.*到.*端)",
        r"(comprehensive|全面|系统性)",
        r"(full.*pipeline|完整.*流程)",
    ],
}


class ComplexityEstimator:
    """ACT-R 启发式复杂度估算器（纯 Python，零外部依赖）

    设计参考：ACT-R 认知架构将任务复杂度分为 L1-L4 四档，
    每档对应不同的子任务数量和认知负载。
    """

    def assess(self, query: str) -> ComplexityAssessment:
        if not query or not query.strip():
            return ComplexityAssessment(
                level=ComplexityLevel.L1_SIMPLE,
                confidence=0.5,
                reason="empty query defaults to L1",
                estimated_subtasks=1,
            )

        query_lower = query.lower()
        scores: dict[ComplexityLevel, int] = dict.fromkeys(ComplexityLevel, 0)
        matched_reasons: list[str] = []

        for level, patterns in _COMPLEXITY_KEYWORDS.items():
            for pattern in patterns:
                if re.search(pattern, query_lower, re.IGNORECASE):
                    scores[level] += 2
                    matched_reasons.append(f"{level.value}: {pattern}")

        for category, keywords in _KEYWORD_WEIGHTS.items():
            for keyword in keywords:
                if keyword.lower() in query_lower:
                    if category in ("planning", "multi_step", "verification"):
                        scores[ComplexityLevel.L3_COMPLEX] += 1
                    elif category in ("research", "code", "data") or category == "creativity":
                        scores[ComplexityLevel.L2_MODERATE] += 1
                    matched_reasons.append(f"keyword({category}): {keyword}")

        word_count = len(query.split())
        if word_count > 50:
            scores[ComplexityLevel.L3_COMPLEX] += 1
        if word_count > 100:
            scores[ComplexityLevel.L4_ADVANCED] += 1

        if not any(scores.values()):
            if word_count <= 6:
                level = ComplexityLevel.L1_SIMPLE
                confidence = 0.45
                reason = "short query (≤6 words) defaults to L1"
            else:
                level = ComplexityLevel.L2_MODERATE
                confidence = 0.4
                reason = "default L2 (no keyword match)"
        else:
            level = max(scores, key=lambda k: scores[k])
            total = sum(scores.values())
            max_score = scores[level]
            confidence = min(0.95, max_score / max(total, 1))
            reason = "; ".join(matched_reasons[:5]) if matched_reasons else "keyword-based"

        subtask_range = level.node_count_range
        estimated_subtasks = min(
            subtask_range[1],
            subtask_range[0] + (word_count // 20),
        )

        return ComplexityAssessment(
            level=level,
            confidence=round(confidence, 2),
            reason=reason,
            estimated_subtasks=estimated_subtasks,
        )
