from __future__ import annotations

from typing import Any, Literal

from loguru import logger
from pydantic import BaseModel, Field

try:
    from langchain_core.prompts import ChatPromptTemplate
except ImportError:
    ChatPromptTemplate = None


class ComplexityAssessment(BaseModel):
    level: Literal["L1", "L2", "L3", "L4"] = Field(
        description="L1单Agent直接回答 / L2简单多Agent串行 / L3需要并行Wave / L4超复杂需要反思迭代",
    )
    subtask_count: int = Field(description="预估子任务数", ge=1, le=20)
    needs_parallel: bool = Field(description="是否需要并行执行")
    needs_reflection: bool = Field(description="是否需要反思迭代")
    needs_deep_search: bool = Field(description="是否需要深度嵌套研究")
    target_agents: list[str] = Field(description="建议调用的Agent slug列表")
    reasoning: str = Field(description="判定理由", max_length=500)


COMPLEXITY_SYSTEM_PROMPT = """你是一个多Agent任务复杂度评估器。

Agent能力清单:
{agent_capabilities}

复杂度等级定义:
- L1: 单Agent即可直接回答, 无需分解, 无并行需求, 无反思需求
- L2: 需要2-3个Agent简单串行协作, 线性流程, 无并行Wave依赖
- L3: 需要4-8个Agent, 有并行Wave依赖, 可能需要条件分支, 复杂度较高
- L4: 超复杂任务(多目标冲突/深度研究/动态重规划概率高), 需要反思迭代或深度嵌套子Agent

输出要求: 必须以JSON格式输出, 字段名为 level, subtask_count, needs_parallel, needs_reflection, needs_deep_search, target_agents, reasoning

评估原则:
1. 优先选最低能覆盖需求的等级 — 避免过度分配Agent造成资源浪费
2. subtask_count必须≥实际需要的最少步骤数, 不要虚高
3. needs_deep_search=True时自动提升为deep_nested (L4+深度嵌套)
4. needs_reflection=True通常意味着L3+级别
5. 每个target_agents必须在能力清单中存在, 选择最小必要集合
6. reasoning用中文简明说明判定依据
"""


class ComplexityEvaluator:
    def __init__(self, config_loader: Any | None = None) -> None:
        from agentportcore.engine.planning.llm_gateway import llm_gateway
        self._llm_gateway = llm_gateway
        self._cl = config_loader
        self._agent_capabilities_cache: str | None = None
        self._dynamic_thresholds: dict[str, Any] | None = None
        self._prompt = ChatPromptTemplate.from_messages([
            ("system", COMPLEXITY_SYSTEM_PROMPT),
            ("human", "{query}"),
        ])

    async def _load_dynamic_thresholds(self) -> dict[str, Any]:
        """从 unified_runtime_config.complexity.thresholds 动态加载阈值."""
        if self._dynamic_thresholds is not None:
            return self._dynamic_thresholds
        try:
            if self._cl is None:
                from agentportcore.engine.config_loader import ConfigDomainLoaderV5
                self._cl = ConfigDomainLoaderV5()
            cfg = await self._cl.load_all()
            thresholds = cfg.get("complexity", {}).get("thresholds", {})
            if thresholds:
                self._dynamic_thresholds = thresholds
                return thresholds
        except Exception as exc:
            logger.debug(f"[ComplexityEvaluator] dynamic thresholds load skipped: {exc}")
        return {}

    async def evaluate_with_planmemory(
        self,
        query: str,
        query_embedding: list[float] | None = None,
        pg_pool: Any | None = None,
    ) -> ComplexityAssessment:
        """增强版: 先查 PlanMemory Hybrid Search, 辅助复杂度评估."""
        thresholds = await self._load_dynamic_thresholds()

        plan_memory_cfg = {}
        try:
            if self._cl is not None:
                cfg = await self._cl.load_all()
                plan_memory_cfg = cfg.get("hybrid_search", {})
        except Exception:
            pass

        search_results = []
        if pg_pool is not None and query_embedding is not None:
            try:
                from agentportcore.engine.config_loader.plan_memory import PlanMemoryRetriever

                retriever = PlanMemoryRetriever(pg_pool=pg_pool, config_loader=self._cl)
                search_results = await retriever.retrieve(
                    query=query,
                    query_embedding=query_embedding,
                    tenant_id="global",
                )
            except Exception as exc:
                logger.debug(f"[ComplexityEvaluator] planmemory search skipped: {exc}")

        assessment = await self.evaluate(query)

        if search_results:
            top = search_results[0]
            if top.get("success_rate", 0) >= 0.8:
                assessment.subtask_count = max(1, assessment.subtask_count - 1)

        return assessment

    async def _get_agent_capabilities(self) -> str:
        if self._agent_capabilities_cache is not None:
            return self._agent_capabilities_cache
        try:
            from agentportcore.engine.config_loader import ConfigDomainLoaderV5
            cl = ConfigDomainLoaderV5()
            all_cfg = await cl.load_all()
            agent_group = all_cfg.get("agent_template", {}) if isinstance(all_cfg, dict) else {}
            if not agent_group:
                agent_group = all_cfg.get("agents", {}) if isinstance(all_cfg, dict) else {}
            if isinstance(agent_group, dict) and agent_group:
                lines = []
                for slug, cfg in list(agent_group.items())[:8]:
                    if isinstance(cfg, dict):
                        name = cfg.get("name", slug)
                        caps = cfg.get("capabilities", []) or cfg.get("tools", [])
                        cap_str = ", ".join(str(c) for c in caps[:5]) if caps else ""
                        lines.append(f"  - {slug}: {name} ({cap_str})")
                    else:
                        lines.append(f"  - {slug}: {cfg}")
                caps = "\n".join(lines)
            else:
                caps = "  (no agent templates configured)"
            self._agent_capabilities_cache = caps
            return caps
        except Exception as exc:
            logger.warning(f"[ComplexityEvaluator] ConfigDomainLoaderV5 load failed: {exc}")
            return "(Agent config unavailable, using defaults)"

    async def evaluate(self, query: str) -> ComplexityAssessment:
        agent_caps = await self._get_agent_capabilities()
        llm = self._llm_gateway.get_chat_model(temperature=0.0)

        from langchain_core.messages import SystemMessage, HumanMessage
        prompt_text = COMPLEXITY_SYSTEM_PROMPT.format(agent_capabilities=agent_caps)
        messages = [
            SystemMessage(content=prompt_text),
            HumanMessage(content=query),
        ]

        try:
            structured_llm = self._llm_gateway.structured(llm, ComplexityAssessment, force_json_object=False)
            result = await structured_llm.ainvoke(messages)
            if isinstance(result, ComplexityAssessment):
                return result
            if isinstance(result, dict):
                return ComplexityAssessment.model_validate(_normalize_assessment_fields(result))
            return _heuristic_fallback(query)
        except Exception as exc:
            logger.warning(f"[ComplexityEvaluator] structured output failed, heuristic fallback: {exc}")
            return _heuristic_fallback(query)

    @staticmethod
    def _extract_json(text: str) -> dict | None:
        import json, re
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = lines[1:] if lines[0].startswith("```") else lines
            lines = lines[:-1] if lines[-1].strip() == "```" else lines
            text = "\n".join(lines).strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
        try:
            obj = json.loads(text)
        except Exception:
            m = re.search(r"\{[\s\S]*\}", text)
            if m:
                try:
                    obj = json.loads(m.group(0))
                except Exception:
                    return None
            else:
                return None
        return _normalize_assessment_fields(obj)



def _normalize_assessment_fields(obj: dict) -> dict:
    level_map = {"complexity_level": "level", "complexity": "level", "grade": "level"}
    count_map = {"task_count": "subtask_count", "num_tasks": "subtask_count", "count": "subtask_count"}
    parallel_map = {"need_parallel": "needs_parallel", "parallel": "needs_parallel"}
    reflection_map = {"need_reflection": "needs_reflection", "reflection": "needs_reflection"}
    deep_map = {"need_deep_search": "needs_deep_search", "deep_search": "needs_deep_search", "deep": "needs_deep_search"}
    agents_map = {"agents": "target_agents", "suggested_agents": "target_agents", "agent_list": "target_agents"}
    reasoning_map = {"rationale": "reasoning", "explanation": "reasoning"}
    result = dict(obj)
    for src, dst in {**level_map, **count_map, **parallel_map, **reflection_map, **deep_map, **agents_map, **reasoning_map}.items():
        if src in result and dst not in result:
            result[dst] = result.pop(src)
    return result
def _heuristic_fallback(query: str) -> ComplexityAssessment:
    keywords_l1 = ["你好", "hello", "hi", "在吗", "谢谢", "再见", "bye", "ok", "好的", "天气怎么样", "时间", "几点", "日期", "今天几号"]
    keywords_l4 = ["深度研究", "deep research", "超复杂", "ultra", "多目标冲突", "multi-objective"]
    keywords_l3 = ["并行", "parallel", "多步骤", "multi-step", "复杂", "复杂问题"]
    multi_intent_markers = ["同时", "并且", "以及", "还要", "然后再", "另外", "此外", "一方面", "另一方面"]
    lq = query.lower()
    if any(k in lq for k in keywords_l1):
        return ComplexityAssessment(level="L1", subtask_count=1, needs_parallel=False, needs_reflection=False, needs_deep_search=False, target_agents=["chatbot"], reasoning="heuristic L1: simple query")
    if any(k in lq for k in keywords_l4):
        return ComplexityAssessment(level="L4", subtask_count=6, needs_parallel=True, needs_reflection=True, needs_deep_search=True, target_agents=["deep_researcher", "critic"], reasoning="heuristic L4")
    if any(k in lq for k in keywords_l3):
        return ComplexityAssessment(level="L3", subtask_count=4, needs_parallel=True, needs_reflection=False, needs_deep_search=False, target_agents=["chatbot"], reasoning="heuristic L3")
    intent_count = sum(1 for m in multi_intent_markers if m in query)
    if intent_count >= 1:
        return ComplexityAssessment(level="L3", subtask_count=2 + intent_count, needs_parallel=True, needs_reflection=False, needs_deep_search=False, target_agents=["chatbot"], reasoning=f"heuristic L3: {intent_count} multi-intent markers")
    return ComplexityAssessment(level="L2", subtask_count=2, needs_parallel=False, needs_reflection=False, needs_deep_search=False, target_agents=["chatbot"], reasoning="heuristic L2")