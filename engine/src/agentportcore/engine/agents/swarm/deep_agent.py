"""DeepAgentBuilder — deepagents.create_deep_agent 封装.

场景 4: L4 超复杂度深度编排 — 内部 planner → search ↔ reflect → synthesis 自循环.
返回 CompiledStateGraph, 作为 swarm 的第 7 个 subgraph node.

Phase 4 增强:
  注入本地通用 Agent 作为 deep_agent 的 subagents, 让 deep_agent 能通过 task 工具
  委派子任务给 chatbot (简单问答) / critic (评审反馈) 等.
"""

from typing import Any

from agentportcore.engine.agents.prompt_registry import DEFAULT_DEEP_AGENT_PROMPT
from deepagents import create_deep_agent


GENERIC_SUBAGENT_SLUGS = ("chatbot", "critic")


def _build_subagent_specs(
    model: Any,
    tool_acl: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """把本地通用 Agent 转换成 deepagents SubAgent TypedDict 格式.

    只注入 chatbot / critic — 这两个是通用辅助 Agent,
    domain 专用 Agent (legal_reviewer / risk_assessor) 由 swarm 层 Send 并行调度,
    不需要 deep_agent 内部再嵌套.

    数据源: agent_registry 中的 Skeleton (swarm 运行时已注册).
    如果 agent_registry 为空 (swarm_mode=off 或尚未启动), 优雅返回空列表.
    """
    try:
        from agentportcore.engine.agents.registry import agent_registry
    except Exception:
        return []

    specs: list[dict[str, Any]] = []

    try:
        all_skeletons = agent_registry.get_all()
    except Exception:
        return []

    slug_to_skeleton = {s.id: s for s in all_skeletons}

    for slug in GENERIC_SUBAGENT_SLUGS:
        skel = slug_to_skeleton.get(slug)
        if skel is None:
            continue

        system_prompt = getattr(skel, "system_prompt", None) or f"你是 {slug} 子 Agent."
        tools = getattr(skel, "tools", []) or []

        specs.append(
            {
                "name": slug,
                "model": model,
                "tools": list(tools),
                "system_prompt": str(system_prompt),
            }
        )

    return specs


class DeepAgentBuilder:
    """构建 deep_agent subgraph — 复用项目 LLM 配置.

    Phase 3 (当前): create_deep_agent + 可选 subagents 注入
    Phase 4 (后续): AsyncSubAgentMiddleware Federation 远程 Agent 调度
    """

    def __init__(
        self,
        system_prompt: str | None = None,
        model: Any = None,
        inject_subagents: bool = True,
    ) -> None:
        self.system_prompt = system_prompt or DEFAULT_DEEP_AGENT_PROMPT
        self._model = model
        self._inject_subagents = inject_subagents

    async def build(self) -> Any:
        """构建 deep_agent CompiledStateGraph.

        实施方案 5.3 deepagents 统一入口:
          优先 deps.agent_factory.create(complexity='L4') → 配置驱动的完整构建.
          失败 (config_loader 不可用 / 依赖缺失) 自动 fallback 到原有轻量逻辑.
        """
        try:
            from agentportcore.engine.application.deps import agent_factory
            if agent_factory is not None:
                graph = await agent_factory.create(
                    complexity='L4',
                    user_input='',
                )
                if graph is not None:
                    from loguru import logger
                    logger.debug("[deep_agent] built via deps.agent_factory (L4)")
                    return graph
        except Exception:
            pass

        from agentportcore.engine.application.deps import llm_factory
        from agentportcore.engine.config.settings import get_settings
        from langgraph.checkpoint.memory import MemorySaver

        s = get_settings()
        model = self._model or llm_factory.create_llm(
            model=s.default_llm_model,
            max_tokens=s.default_llm_max_tokens,
        )

        from agentportcore.engine.agents.domain_tools import (
            get_knowledge_tools,
            get_web_search_tools,
        )
        from agentportcore.engine.agents.memory.tools import get_memory_tools

        fallback_tools = get_memory_tools(uid="default-user")
        fallback_tools.extend(get_knowledge_tools(uid="default-user"))
        fallback_tools.extend(get_web_search_tools())

        fallback_system_prompt = (
            f"{self.system_prompt}\n\n"
            "【知识库检索指引】\n"
            "当用户询问事实性信息、公司/产品/人物资料、文档内容等问题时，"
            "必须优先使用 kb_search 工具检索知识库，不要使用文件系统工具(ls/read_file/glob/grep)去查找这些信息。"
            "若未指定 kb_id/kb_ids，kb_search 会自动检索你可见的全部知识库并按相关性排序；"
            "若用户手动选择了知识库，所选库优先级最高，其余库按相关性倒序追加。\n\n"
            "【知识库来源标注】\n"
            "当 kb_search 返回了检索内容，回答末尾必须标注来源知识库名称，格式：「来源：知识库A、知识库B」；"
            "若内容来自多个知识库，需分别列出。\n\n"
            "【知识库降级规则】\n"
            "当 kb_search 返回「无匹配内容」时，不要直接回答「知识库中没有相关内容」，"
            "应立即尝试 web_search 联网搜索；若 web_search 也无结果，再使用 sandbox 工具在本地文件系统查找，"
            "或基于已有知识回答并说明依据。\n\n"
            "【联网搜索指引】\n"
            "当用户询问需要实时/外部信息的问题（如天气、新闻、股价、汇率、招聘岗位、行业趋势、API文档、常识性事实等）时，"
            "必须优先使用 web_search 工具联网搜索，不要使用文件系统工具(ls/read_file/glob/grep/execute)去查找这些信息。"
            "当前日期/时间/星期已由系统注入（见末尾 [当前时间]），「现在几点/今天几号/今天星期几」直接据此回答，严禁用 web_search 或 sandbox 去获取时间。"
            "你自己明确知道的常识可直接回答，无需调工具。"
        )

        if "[当前时间] 现在是" not in fallback_system_prompt:
            from agentportcore.engine.agents.base import _current_datetime_note

            fallback_system_prompt = fallback_system_prompt + _current_datetime_note()

        subagents: list[dict[str, Any]] | None = None
        if self._inject_subagents:
            subagents = _build_subagent_specs(model)
            if subagents:
                from loguru import logger

                logger.debug(f"[deep_agent] injected {len(subagents)} subagents: {[s['name'] for s in subagents]}")

        graph = create_deep_agent(
            model=model,
            tools=fallback_tools,
            system_prompt=fallback_system_prompt,
            checkpointer=MemorySaver(),
            name="deep_agent",
            debug=False,
            subagents=subagents or None,
        )

        return graph