from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentportcore.engine.config.settings import get_settings
from loguru import logger


@dataclass
class RouteDecision:
    primary_agent: str
    plan: str
    complexity_level: str
    sub_agents: list[str] | None = None
    need_verify: bool = False
    confidence: float = 0.5
    strategy: str = "heuristic"


class MetaAgentRouterV2:
    """方案12升级版：Embedding + 关键词 混合路由引擎。

    支持三种路由策略（通过 settings.router_strategy 配置）：
    - heuristic: 纯关键词 + 规则（兼容旧版）
    - embedding: 纯向量相似度匹配
    - hybrid: 混合权重融合（default）

    复杂度估算从纯关键词 → 特征向量（len + 关键词密度 + 语义密度）。
    """

    def __init__(self) -> None:
        self._agent_index: dict[str, dict[str, Any]] = {}
        self._agent_embeddings: dict[str, list[float]] = {}
        self._initialized = False

    async def initialize(self, agents: list[dict[str, Any]]) -> None:
        for agent in agents:
            agent_id = agent.get("id") or agent.get("name", "")
            self._agent_index[agent_id] = agent

        await self._precompute_embeddings()
        self._initialized = True
        logger.info(
            f"MetaAgentRouterV2 initialized with {len(agents)} agents, strategy={get_settings().router_strategy}"
        )

    async def _precompute_embeddings(self) -> None:
        settings = get_settings()
        if settings.router_strategy == "heuristic":
            return

        from agentportcore.engine.application.deps import embeddings

        texts = []
        agent_ids = []
        for aid, agent in self._agent_index.items():
            cap_text = " ".join(agent.get("capabilities", []))
            desc_text = agent.get("description", "")
            text = f"{aid} {cap_text} {desc_text}"
            texts.append(text)
            agent_ids.append(aid)

        if texts:
            try:
                embs = await embeddings.embed(texts)
                for aid, emb in zip(agent_ids, embs, strict=False):
                    self._agent_embeddings[aid] = emb
                logger.info(f"precomputed embeddings for {len(texts)} agents")
            except Exception as exc:
                logger.warning(f"agent embedding precompute failed, falling back to heuristic: {exc}")

    async def route(self, user_query: str, available_agents: list[dict[str, Any]] | None = None) -> RouteDecision:
        settings = get_settings()
        strategy = settings.router_strategy

        query_lower = user_query.lower().strip()
        complexity = self._estimate_complexity_v2(user_query)

        if strategy == "embedding" and self._agent_embeddings:
            candidates = await self._rank_by_embedding(user_query, available_agents or list(self._agent_index.values()))
        elif strategy == "hybrid" and self._agent_embeddings:
            candidates = await self._rank_hybrid(
                user_query, query_lower, available_agents or list(self._agent_index.values())
            )
        else:
            candidates = self._rank_by_keyword(query_lower, available_agents or list(self._agent_index.values()))

        if not candidates:
            return RouteDecision(
                primary_agent="ChatbotAgent",
                plan="direct",
                complexity_level=complexity,
                strategy="heuristic",
            )

        if complexity in ("L3", "L4"):
            for c in candidates:
                if c.get("can_orchestrate") is True:
                    c["_score"] = round(c.get("_score", 0.0) * 1.1, 4)
            candidates.sort(key=lambda x: x.get("_score", 0.0), reverse=True)

        primary_candidates = self._filter_candidates_for_complexity(candidates, complexity, role="primary")
        sub_candidates = self._filter_candidates_for_complexity(candidates, complexity, role="sub")

        if not primary_candidates:
            logger.warning(f"no suitable primary agent for complexity={complexity}, falling back to ChatbotAgent")
            return RouteDecision(
                primary_agent="ChatbotAgent",
                plan="direct",
                complexity_level=complexity,
                strategy=strategy,
            )

        primary = primary_candidates[0]
        primary_id = primary.get("id") or primary.get("name", "ChatbotAgent")
        confidence = primary.get("_score", 0.5)

        if complexity == "L1":
            return RouteDecision(
                primary_agent=primary_id,
                plan="direct",
                complexity_level=complexity,
                confidence=confidence,
                strategy=strategy,
            )
        elif complexity == "L2":
            sub_pool = sub_candidates if sub_candidates else candidates[1:]
            sub = (sub_pool[0].get("id") or sub_pool[0].get("name")) if sub_pool else None
            return RouteDecision(
                primary_agent=primary_id,
                plan="sequential",
                complexity_level=complexity,
                sub_agents=[sub] if sub else None,
                confidence=confidence,
                strategy=strategy,
            )
        elif complexity == "L3":
            return RouteDecision(
                primary_agent=primary_id,
                plan="plan_execute",
                complexity_level=complexity,
                confidence=confidence,
                strategy=strategy,
            )
        else:
            sub_pool = sub_candidates if sub_candidates else candidates[1:]
            sub_ids = []
            for c in sub_pool[:3]:
                sid = c.get("id") or c.get("name")
                if sid and sid != primary_id:
                    sub_ids.append(sid)
            return RouteDecision(
                primary_agent=primary_id,
                plan="full_orchestration",
                complexity_level=complexity,
                sub_agents=sub_ids if sub_ids else None,
                need_verify=True,
                confidence=confidence,
                strategy=strategy,
            )

    @staticmethod
    def _filter_candidates_for_complexity(
        candidates: list[dict[str, Any]],
        complexity: str,
        *,
        role: str = "primary",
    ) -> list[dict[str, Any]]:
        if complexity == "L1":
            return candidates

        if role == "primary":
            if complexity in ("L3", "L4"):
                plan_required = "plan_execute"
                filtered = [
                    c for c in candidates
                    if c.get("can_orchestrate") is True
                    and plan_required in c.get("supported_plan_levels", ("direct",))
                ]
                if filtered:
                    return filtered
                logger.warning(
                    f"[router] no can_orchestrate=True agent for complexity={complexity}, "
                    f"falling back to top candidate with supported_plan_levels containing direct"
                )
                fallback = [
                    c for c in candidates
                    if "direct" in c.get("supported_plan_levels", ("direct",))
                ]
                return fallback or candidates
            return candidates

        if role == "sub":
            if complexity in ("L2", "L4"):
                filtered = [
                    c for c in candidates
                    if c.get("is_subagent_capable", True) is True
                ]
                if filtered:
                    return filtered
                logger.warning(
                    f"[router] no is_subagent_capable=True agent for complexity={complexity}"
                )
                return []
            return candidates

        return candidates

    def _estimate_complexity_v2(self, query: str) -> str:
        keywords_l4 = [
            "架构",
            "系统设计",
            "分布式",
            "微服务",
            "多agent",
            "多智能体",
            "编排",
            "orchestration",
            "全流程",
            "pipeline",
            "架构设计",
            "并行",
            "完整项目",
            "完整方案",
            "规划+",
            "全链路",
        ]
        keywords_l3 = [
            "分析",
            "调研",
            "方案",
            "框架",
            "优化",
            "重构",
            "review",
            "评估",
            "对比分析",
            "方案设计",
            "项目",
            "规划",
            "先规划",
            "先分析",
            "再实现",
            "再并行",
            "综合",
            "步骤",
        ]
        keywords_l2 = [
            "写",
            "生成",
            "总结",
            "翻译",
            "对比",
            "推荐",
            "帮我做",
            "整理",
            "列出",
            "先查",
            "然后",
        ]

        query_lower = query.lower()
        l4_score = sum(1 for k in keywords_l4 if k in query_lower)
        l3_score = sum(1 for k in keywords_l3 if k in query_lower)
        l2_score = sum(1 for k in keywords_l2 if k in query_lower)

        length = len(query)
        feature_density = (l4_score + l3_score * 0.7 + l2_score * 0.3) / max(length / 50, 1)

        if length > 300 or l4_score >= 2 or (l4_score >= 1 and feature_density > 0.5):
            return "L4"
        elif length > 150 or l3_score >= 2 or (l3_score >= 1 and l4_score >= 1):
            return "L3"
        elif l2_score >= 1 or length > 80:
            return "L2"
        return "L1"

    async def _rank_by_embedding(self, query: str, agents: list[dict[str, Any]]) -> list[dict[str, Any]]:

        from agentportcore.engine.application.deps import embeddings

        if not self._agent_embeddings:
            return self._rank_by_keyword(query.lower(), agents)

        try:
            query_emb = (await embeddings.embed([query]))[0]
        except Exception:
            return self._rank_by_keyword(query.lower(), agents)

        scored = []
        for agent in agents:
            aid = agent.get("id") or agent.get("name", "")
            agent_emb = self._agent_embeddings.get(aid)
            if agent_emb and len(agent_emb) == len(query_emb):
                score = self._cosine_similarity(query_emb, agent_emb)
            else:
                score = 0.0
            enriched = {**agent, "_score": score}
            scored.append(enriched)

        scored.sort(key=lambda x: x["_score"], reverse=True)
        return scored

    async def _rank_hybrid(self, query: str, query_lower: str, agents: list[dict[str, Any]]) -> list[dict[str, Any]]:
        settings = get_settings()
        emb_weight = settings.router_embedding_weight
        kw_weight = settings.router_keyword_weight

        kw_ranked = self._rank_by_keyword(query_lower, agents)
        emb_ranked = await self._rank_by_embedding(query, agents)

        kw_scores = {a.get("id") or a.get("name", ""): a.get("_score", 0) for a in kw_ranked}
        emb_scores = {a.get("id") or a.get("name", ""): a.get("_score", 0) for a in emb_ranked}

        unified = []
        for agent in agents:
            aid = agent.get("id") or agent.get("name", "")
            kw = kw_scores.get(aid, 0)
            emb = emb_scores.get(aid, 0)
            combined = kw_weight * kw + emb_weight * emb
            enriched = {**agent, "_score": combined}
            unified.append(enriched)

        unified.sort(key=lambda x: x["_score"], reverse=True)
        return unified

    def _rank_by_keyword(self, query_lower: str, agents: list[dict[str, Any]]) -> list[dict[str, Any]]:
        scored = []
        for agent in agents:
            score = 0.0
            for cap in agent.get("capabilities", []):
                if isinstance(cap, str) and cap.lower() in query_lower:
                    score += 2.0
            desc = agent.get("description", "").lower()
            name = agent.get("name", "").lower()
            aid = (agent.get("id") or "").lower()
            if name and any(w in query_lower for w in name.split("_")):
                score += 3.0
            if aid and any(w in query_lower for w in aid.split("_")):
                score += 3.0
            if desc:
                desc_words = desc.split()[:8]
                hit = sum(1 for w in desc_words if w in query_lower)
                score += hit * 0.5
            enriched = {**agent, "_score": score}
            scored.append(enriched)

        scored.sort(key=lambda x: x["_score"], reverse=True)
        return scored

    @staticmethod
    def _cosine_similarity(a: list[float], b: list[float]) -> float:
        import math

        dot = sum(x * y for x, y in zip(a, b, strict=False))
        norm_a = math.sqrt(sum(x * x for x in a))
        norm_b = math.sqrt(sum(x * x for x in b))
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return dot / (norm_a * norm_b)


router = MetaAgentRouterV2()
