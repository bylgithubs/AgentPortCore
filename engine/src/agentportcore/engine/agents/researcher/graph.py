from __future__ import annotations

from typing import Any, TypedDict

from agentportcore.engine.agents.base import BaseAgent, prepare_runtime_context
from langgraph.graph import END, StateGraph
from loguru import logger


class ResearcherState(TypedDict, total=False):
    messages: list
    research_plan: list[str]
    findings: list[str]
    missing_angles: list[str]
    synthesis_complete: bool
    search_iterations: int
    max_iterations: int


RESEARCHER_PROMPT = """你是一个深度研究智能体（DeepResearcherAgent），专注于复杂主题的系统性研究。

你的核心能力：
1. 规划研究路线图（plan_execute 模式下作为主智能体）
2. 协调多个子智能体并行收集信息（full_orchestration 模式）
3. 综合多源信息并输出结构化研究报告
4. 在不确定时主动提出验证步骤

你可以：
- 调用知识检索工具查询内部知识库
- 使用 sandbox 执行分析脚本
- 通过 SubAgent 委派专项任务

你不能：
- 跳过信息源评估直接下结论
- 忽视反证
"""


class DeepResearcherAgent(BaseAgent):
    name = "深度研究智能体"
    description = "复杂主题系统性研究、多源信息综合、结构化报告生成，支持 L3/L4 多层编排"
    capabilities = [
        "deep_research",
        "planning",
        "knowledge_query",
        "document_analysis",
        "tool_use",
    ]
    context_schema_slug = "ResearcherContext"
    default_config = {
        "temperature": 0.4,
        "max_tokens": 8192,
        "tool_approval_mode": "default",
        "prompt_scene": "researcher",
    }
    max_subagent_depth = 2
    is_subagent_capable = True
    supported_plan_levels = ("direct", "sequential", "plan_execute", "full_orchestration")
    can_orchestrate = True
    exposes_as_tool = True

    async def _build_graph(self, context: dict) -> Any:
        from agentportcore.engine.application.deps import llm_factory

        ctx = await prepare_runtime_context(context)

        model = llm_factory.create_llm(
            model=ctx["model"],
            temperature=ctx["temperature"],
            max_tokens=ctx["max_tokens"],
        )

        tools = list(ctx.get("tools") or [])
        default_tools = await self.get_default_tools(ctx, is_subagent=False)
        if not ctx.get("disable_default_tools"):
            tools.extend(default_tools)

        graph_builder = StateGraph(ResearcherState)

        async def planner_node(state: ResearcherState) -> dict:
            messages = state.get("messages", [])
            try:
                resp = await model.ainvoke(
                    [{"type": "system", "content": f"{RESEARCHER_PROMPT}\n\n请先规划研究路线图（3-5 个步骤）。"}, *messages]
                )
                plan_text = getattr(resp, "content", str(resp))
                plan = [line.strip("- ").strip() for line in plan_text.split("\n") if line.strip("- ").strip()]
                return {"research_plan": plan[:5], "search_iterations": 0, "max_iterations": state.get("max_iterations", 3)}
            except Exception as exc:
                logger.debug(f"planner_node fallback: {exc}")
                return {
                    "research_plan": ["收集信息", "分析整理", "综合报告"],
                    "search_iterations": 0,
                    "max_iterations": state.get("max_iterations", 3),
                }

        async def search_node(state: ResearcherState) -> dict:
            findings = list(state.get("findings", []))
            state.get("messages", [])
            angles = state.get("missing_angles", [])
            plan = state.get("research_plan", [])

            if not findings and plan:
                search_queries = plan
            elif angles:
                search_queries = angles
            else:
                search_queries = ["继续搜集相关信息"]

            findings.append(f"[search] 查询: {search_queries}")
            iters = state.get("search_iterations", 0) + 1

            return {
                "findings": findings,
                "search_iterations": iters,
                "missing_angles": [],
            }

        async def reflect_node(state: ResearcherState) -> dict:
            findings = state.get("findings", [])
            state.get("messages", [])
            iters = state.get("search_iterations", 0)
            max_iters = state.get("max_iterations", 3)

            if iters >= max_iters:
                return {"synthesis_complete": True, "missing_angles": []}

            try:
                resp = await model.ainvoke(
                    [
                        {
                            "type": "system",
                            "content": "你是研究反思者。评估已收集的信息是否充足，若还有缺失角度请列出（每行一个），若充足返回 'COMPLETE'。",
                        },
                        {"type": "human", "content": f"已收集: {findings[-3:]}"},
                    ]
                )
                text = getattr(resp, "content", str(resp)).strip()
                if text.upper() == "COMPLETE" or "完整" in text or "充足" in text:
                    return {"synthesis_complete": True, "missing_angles": []}
                missing = [line.strip("- ").strip() for line in text.split("\n") if line.strip() and line.strip("- ").strip() != "COMPLETE"]
                if not missing:
                    return {"synthesis_complete": True, "missing_angles": []}
                return {"synthesis_complete": False, "missing_angles": missing[:3]}
            except Exception as exc:
                logger.debug(f"reflect_node fallback: {exc}")
                return {"synthesis_complete": iters >= max_iters, "missing_angles": [] if iters >= max_iters else ["补充搜索"]}

        async def synthesis_node(state: ResearcherState) -> dict:
            findings = state.get("findings", [])
            messages = state.get("messages", [])
            try:
                resp = await model.ainvoke(
                    [
                        {
                            "type": "system",
                            "content": f"{RESEARCHER_PROMPT}\n\n请根据以下研究发现输出结构化报告。",
                        },
                        {"type": "human", "content": f"研究发现: {findings}"},
                    ]
                )
                content = getattr(resp, "content", str(resp))
                return {"messages": [*messages, {"type": "assistant", "content": content}]}
            except Exception as exc:
                logger.debug(f"synthesis_node fallback: {exc}")
                summary = "\n".join(findings)
                return {"messages": [*messages, {"type": "assistant", "content": f"研究报告摘要:\n{summary}"}]}

        def reflect_gate(state: ResearcherState) -> str:
            if state.get("synthesis_complete"):
                return "synthesis"
            if state.get("search_iterations", 0) >= state.get("max_iterations", 3):
                return "synthesis"
            return "search"

        graph_builder.add_node("planner", planner_node)
        graph_builder.add_node("search", search_node)
        graph_builder.add_node("reflect", reflect_node)
        graph_builder.add_node("synthesis", synthesis_node)

        graph_builder.set_entry_point("planner")
        graph_builder.add_edge("planner", "search")
        graph_builder.add_edge("search", "reflect")
        graph_builder.add_conditional_edges("reflect", reflect_gate, {
            "search": "search",
            "synthesis": "synthesis",
        })
        graph_builder.add_edge("synthesis", END)

        graph = graph_builder.compile(checkpointer=self._get_checkpointer())

        logger.debug(
            f"DeepResearcherAgent graph built (4 nodes: planner→search↔reflect→synthesis, "
            f"tools={len(tools)}, model={ctx['model']})"
        )
        return graph

    async def get_default_tools(
        self,
        context: dict[str, Any],
        *,
        is_subagent: bool = False,
    ) -> list[Any]:
        return self._default_tools()

    def _default_tools(self) -> list:
        from agentportcore.engine.agents.domain_tools import get_web_search_tools
        from agentportcore.engine.agents.memory.tools import get_memory_tools
        from agentportcore.engine.domain.entities.tool_result import ToolResult, ok

        web_search = get_web_search_tools()[0]
        memory_tools = get_memory_tools(uid="default-user")

        import functools

        from langchain_core.tools import StructuredTool

        async def knowledge_search(query: str, top_k: int = 5):
            """在内部知识库中检索相关文档片段。"""
            return ok(text=f"[knowledge_search stub] query={query}, top_k={top_k}")

        @functools.wraps(knowledge_search)
        async def _ks_wrapped(*args, **kwargs):
            result = await knowledge_search(*args, **kwargs)
            return result.to_llm_text(), result

        ks_tool = StructuredTool.from_function(
            coroutine=_ks_wrapped,
            name="knowledge_search",
            description="在内部知识库中检索相关文档片段。",
            response_format="content_and_artifact",
        )

        return [*memory_tools, web_search, ks_tool]
