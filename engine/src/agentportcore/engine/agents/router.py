from __future__ import annotations

import json as _json
from dataclasses import dataclass
from typing import Any

from agentportcore.engine.config.settings import get_settings
from loguru import logger

HEURISTIC_HIGH_THRESHOLD = 0.82
HEURISTIC_LOW_THRESHOLD = 0.55

COMPLEXITY_PROMPT_TEMPLATE = """You are a task complexity classifier.
Classify the user's intent into exactly one level:

L1: Single-step query that can be answered directly by one agent without planning
L2: Sequential multi-step that benefits from a brief planning → execution flow
L3: Clear planner → executor pattern with >1 specialized agent
L4: Full orchestration with parallel branches, verification, and synthesis

Respond ONLY with valid JSON:
{{"level": "L1|L2|L3|L4", "reason": "<5 words>", "confidence": 0.0-1.0}}

User query:
{query}
"""


@dataclass
class RouteDecision:
    primary_agent: str
    plan: str
    complexity_level: str
    sub_agents: list[str] | None = None
    need_verify: bool = False
    confidence: float = 0.5
    strategy: str = "heuristic"
    complexity_confidence: float = 0.5
    complexity_source: str = "heuristic"
    instance_candidates: dict[str, Any] | None = None


class MetaAgentRouterV2:
    """方案12升级版：Embedding + 关键词 混合路由引擎。

    支持三种路由策略（通过 settings.router_strategy 配置）：
    - heuristic: 纯关键词 + 规则（兼容旧版）
    - embedding: 纯向量相似度匹配
    - hybrid: 混合权重融合（default）

    复杂度估算从纯关键词 → 启发式+LLM双轨分层判定器。
    """

    def __init__(self) -> None:
        self._agent_index: dict[str, dict[str, Any]] = {}
        self._agent_embeddings: dict[str, list[float]] = {}
        self._initialized = False

        self._agent_keywords: dict[str, list[str]] = {
            "LegalReviewerAgent": [
                "合同", "条款", "审查", "合规", "法律", "法务", "协议",
                "contract", "legal", "compliance", "agreement", "law",
            ],
            "RiskAssessorAgent": [
                "风险", "评估", "风控", "安全", "quantitative", "assessment",
                "risk", "威胁", "漏洞", "缓解",
            ],
            "CriticAgent": [
                "批判", "缺点", "问题", "反思", "反证", "争议", "debate",
                "counterfactual", "批评", "不好", "不足之处",
            ],
            "DeepResearcherAgent": [
                "研究", "调研", "分析报告", "report", "research", "investigate",
                "深度分析", "多源", "综述", "survey",
            ],
            "ChatbotAgent": [
                "你好", "自我介绍", "简单", "介绍自己", "问候", "hello", "hi",
            ],
        }

        self._complexity_keywords_l4 = [
            "架构", "系统设计", "分布式", "微服务", "多agent", "多智能体",
            "编排", "orchestration", "全流程", "pipeline", "架构设计",
            "并行", "完整项目", "完整方案", "规划+", "全链路",
        ]
        self._complexity_keywords_l3 = [
            "分析", "调研", "方案", "框架", "优化", "重构",
            "review", "评估", "对比分析", "方案设计", "项目",
            "规划", "先规划", "先分析", "再实现", "再并行",
            "综合", "步骤",
        ]
        self._complexity_keywords_l2 = [
            "写", "生成", "总结", "翻译", "对比", "推荐",
            "帮我做", "整理", "列出", "先查", "然后",
        ]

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
        import traceback as _tb
        _inside_swarm_v20 = any(
            "swarm_v20" in f.filename and not f.filename.endswith("agents/router.py")
            for f in _tb.extract_stack()
        )
        if not _inside_swarm_v20:
            logger.debug(
                "[MetaAgentRouterV2] called outside swarm_v20 route_node — "
                "MetaAgentRouterV2 is the complexity-judgment core (L1/L3/L4), "
                "NOT deprecated. The OLD swarm.router.SwarmRouter is permanently deprecated since 2026-11-03."
            )
        if not self._initialized and not available_agents:
            try:
                import importlib
                import pkgutil
                import agentportcore.engine.agents as agents_pkg

                for finder, mod_name, is_pkg in pkgutil.walk_packages(
                    agents_pkg.__path__, agents_pkg.__name__ + "."
                ):
                    if ".swarm." in mod_name:
                        continue
                    if mod_name.endswith(".graph"):
                        try:
                            importlib.import_module(mod_name)
                        except Exception:
                            pass

                from agentportcore.engine.agents.base import BaseAgent

                agents = []
                for cls in BaseAgent.__subclasses__():
                    try:
                        inst = cls()
                        m = {
                            "id": inst.id,
                            "name": cls.__name__,
                            "description": getattr(inst, "description", ""),
                            "capabilities": list(getattr(inst, "capabilities", [])),
                            "can_orchestrate": True,
                        }
                        agents.append(m)
                    except Exception as exc:
                        logger.debug(f"[MetaAgentRouterV2] skip agent {cls.__name__}: {exc}")
                if agents:
                    await self.initialize(agents)
            except Exception as exc:
                logger.warning(f"[MetaAgentRouterV2] auto-init failed: {exc}")

        settings = get_settings()
        strategy = settings.router_strategy

        query_lower = user_query.lower().strip()
        complexity, complexity_conf, complexity_src = await self._fused_complexity_judge(user_query)

        if strategy == "embedding" and self._agent_embeddings:
            candidates = await self._rank_by_embedding(user_query, available_agents or list(self._agent_index.values()))
        elif strategy == "hybrid" and self._agent_embeddings:
            candidates = await self._rank_hybrid(
                user_query, query_lower, available_agents or list(self._agent_index.values())
            )
        else:
            candidates = self._rank_by_keyword(query_lower, available_agents or list(self._agent_index.values()))

        common_kwargs = dict(
            complexity_confidence=complexity_conf,
            complexity_source=complexity_src,
        )

        if not candidates:
            return RouteDecision(
                primary_agent="ChatbotAgent",
                plan="direct",
                complexity_level=complexity,
                strategy="heuristic",
                **common_kwargs,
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
                **common_kwargs,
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
                **common_kwargs,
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
                **common_kwargs,
            )
        elif complexity == "L3":
            sub_pool = sub_candidates if sub_candidates else candidates[1:]
            sub_ids = []
            for c in sub_pool[:3]:
                sid = c.get("id") or c.get("name")
                if sid and sid != primary_id:
                    sub_ids.append(sid)
            return RouteDecision(
                primary_agent=primary_id,
                plan="plan_execute",
                complexity_level=complexity,
                sub_agents=sub_ids if sub_ids else None,
                confidence=confidence,
                strategy=strategy,
                **common_kwargs,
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
                **common_kwargs,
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

    async def _estimate_complexity_v2(self, query: str) -> tuple[str, float]:
        """启发式复杂度判定 → (level, confidence).

        多特征: 关键词密度 + 长度信号 + embedding 语义扩散度
        """
        query_lower = query.lower()
        l4_score = sum(1 for k in self._complexity_keywords_l4 if k in query_lower)
        l3_score = sum(1 for k in self._complexity_keywords_l3 if k in query_lower)
        l2_score = sum(1 for k in self._complexity_keywords_l2 if k in query_lower)
        length = len(query)

        embedding_spread = await self._compute_embedding_spread(query)

        weighted_raw = (
            l4_score * 3.0 + l3_score * 1.5 + l2_score * 0.5
        ) / max(length / 50, 1)
        length_signal = min(length / 300, 1.0)
        combined_score = weighted_raw * 0.6 + length_signal * 0.2 + embedding_spread * 0.2

        if combined_score >= 2.5 or (l4_score >= 2 and embedding_spread >= 0.4):
            level = "L4"
            confidence = self._level_confidence(combined_score, threshold=2.5, ceiling=4.0)
        elif combined_score >= 1.2 or l3_score >= 2:
            level = "L3"
            confidence = self._level_confidence(combined_score, threshold=1.2, ceiling=2.5)
        elif combined_score >= 0.5 or l2_score >= 1:
            level = "L2"
            confidence = self._level_confidence(combined_score, threshold=0.5, ceiling=1.2)
        else:
            level = "L1"
            confidence = self._level_confidence(combined_score, threshold=0.0, ceiling=0.5)

        return level, confidence

    @staticmethod
    def _level_confidence(score: float, threshold: float, ceiling: float) -> float:
        span = ceiling - threshold
        if span <= 0:
            return 0.95
        normalized = (score - threshold) / span
        return round(min(0.5 + normalized * 0.45, 0.95), 4)

    async def _compute_embedding_spread(self, query: str) -> float:
        """query 与所有已注册 agent embedding 的余弦分布标准差 × 2。

        分布越分散 → 可能涉及多领域 → 复杂度越高。
        """
        if not self._agent_embeddings:
            return 0.3
        try:
            from agentportcore.engine.application.deps import embeddings

            query_emb = (await embeddings.embed([query]))[0]
            sims = []
            for agent_emb in self._agent_embeddings.values():
                if len(agent_emb) == len(query_emb):
                    sim = self._cosine_similarity(query_emb, agent_emb)
                    sims.append(sim)
            if not sims:
                return 0.3
            mean = sum(sims) / len(sims)
            variance = sum((s - mean) ** 2 for s in sims) / len(sims)
            spread = min(variance**0.5 * 2.0, 1.0)
            return round(spread, 4)
        except Exception:
            return 0.3

    async def _llm_complexity_judge(self, query: str) -> tuple[str, float]:
        """轻量 LLM call 获取 (level, confidence). Token ≈ 200."""
        from agentportcore.engine.application.deps import llm_gateway

        prompt = COMPLEXITY_PROMPT_TEMPLATE.format(query=query[:800])
        try:
            text = await llm_gateway.invoke_text(prompt, temperature=0.1)
            json_str = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            parsed = _json.loads(json_str)
            level = parsed.get("level", "L1")
            conf = float(parsed.get("confidence", 0.6))
            reason = parsed.get("reason", "")
            logger.debug(f"[complexity] llm judge: {level} (conf={conf}, reason={reason})")
            return level, conf
        except Exception as exc:
            logger.warning(f"[complexity] llm judge failed: {exc}, falling back to heuristic")
            return "L1", 0.5

    async def _fused_complexity_judge(self, query: str) -> tuple[str, float, str]:
        """融合启发式 + 可选 LLM 判定。

        返回 (level, confidence, source), source ∈ {"heuristic", "hybrid", "llm"}.
        触发 LLM 条件: enable_llm_complexity=True AND (h_conf < HIGH_THRESHOLD OR h_level ∈ L3/L4).
        纯 "llm" 源触发: LLM 置信度 ≥ 0.85 且与启发式分歧较大 (≥1 level 差).
        """
        settings = get_settings()
        h_level, h_conf = await self._estimate_complexity_v2(query)

        if not settings.enable_llm_complexity:
            self._emit_complexity_metrics("heuristic_disabled")
            return h_level, round(h_conf, 4), "heuristic"

        if h_conf >= HEURISTIC_HIGH_THRESHOLD:
            self._emit_complexity_metrics("heuristic_high_confidence")
            return h_level, h_conf, "heuristic"

        if h_conf < HEURISTIC_LOW_THRESHOLD or h_level in ("L3", "L4"):
            llm_level, llm_conf = await self._llm_complexity_judge(query)
            fused_conf = round(h_conf * 0.4 + llm_conf * 0.6, 4)
            if h_level == llm_level:
                fused_conf = round(min(fused_conf + 0.15, 0.98), 4)
                self._emit_complexity_metrics("hybrid_agree")
                return llm_level, fused_conf, "hybrid"

            _level_rank = {"L1": 1, "L2": 2, "L3": 3, "L4": 4}
            _gap = abs(_level_rank.get(h_level, 0) - _level_rank.get(llm_level, 0))
            if llm_conf >= 0.85 and _gap >= 1:
                logger.debug(
                    f"[complexity] level disagreement: heuristic={h_level}, llm={llm_level}, "
                    f"conf={h_conf}/{llm_conf}, gap={_gap} → pure llm"
                )
                self._emit_complexity_metrics("llm_override")
                return llm_level, round(llm_conf, 4), "llm"

            logger.debug(
                f"[complexity] level disagreement: heuristic={h_level}, llm={llm_level}, "
                f"conf={h_conf}/{llm_conf} → using llm (hybrid)"
            )
            self._emit_complexity_metrics("hybrid_disagree")
            return llm_level, fused_conf, "hybrid"

        self._emit_complexity_metrics("heuristic_default")
        return h_level, round(h_conf, 4), "heuristic"

    @staticmethod
    def _emit_complexity_metrics(reason: str) -> None:
        try:
            from agentportcore.engine.infrastructure import metrics
            metrics.incr(
                "agentportcore_complexity_fallback",
                labels={"reason": reason},
            )
        except Exception:
            pass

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
            agent_id = agent.get("id") or ""
            if name and any(w in query_lower for w in name.split("_")):
                score += 3.0
            if aid and any(w in query_lower for w in aid.split("_")):
                score += 3.0
            if desc:
                desc_words = desc.split()[:8]
                hit = sum(1 for w in desc_words if w in query_lower)
                score += hit * 0.5

            for akw in self._agent_keywords.get(agent_id, []):
                if akw.lower() in query_lower:
                    score += 4.0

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