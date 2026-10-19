from __future__ import annotations

from typing import Any

from loguru import logger


class ManifestGraphBuilder:
    """从 Agent manifest 构建并编译 LangGraph StateGraph。"""

    def build(self, manifest: dict[str, Any]) -> Any:
        try:
            from langgraph.graph import END, START, StateGraph
        except ImportError:
            logger.warning("LangGraph not installed, build returns None")
            return None

        nodes = manifest.get("nodes", [])
        edges = manifest.get("edges", [])
        system_prompt = manifest.get("system_prompt", "")

        try:
            state_schema = self._resolve_state_schema(manifest)
            graph = StateGraph(state_schema)
        except Exception as e:
            logger.error(f"Failed to create StateGraph: {e}")
            return None

        for node_def in nodes:
            node_name = node_def["name"]
            handler = self._make_node_handler(node_def, system_prompt)
            graph.add_node(node_name, handler)

        for edge in edges:
            src = edge["from"]
            dst = edge["to"]
            norm_src = START if src in ("__start__", "start", START) else src
            norm_dst = END if dst in ("__end__", "end", END) else dst
            graph.add_edge(norm_src, norm_dst)

        return graph.compile()

    def _resolve_state_schema(self, manifest: dict[str, Any]) -> type | dict:
        schema = manifest.get("state_schema")
        if schema is None or isinstance(schema, str):
            from typing import TypedDict

            class DefaultState(TypedDict, total=False):
                messages: list
                user_input: str

            return DefaultState
        return schema

    def _make_node_handler(self, node_def: dict[str, Any], system_prompt: str) -> Any:
        node_type = node_def.get("type", "llm")

        if node_type == "llm":
            from agentmesh.shared.config.settings import get_settings

            settings = get_settings()
            model_name = node_def.get("model") or settings.LLM_MODEL or "gpt-4o-mini"
            api_key = settings.LLM_API_KEY
            base_url = settings.LLM_BASE_URL or None

            async def llm_node(state: dict) -> dict:
                try:
                    from langchain_openai import ChatOpenAI

                    llm_kwargs: dict[str, Any] = {"model": model_name}
                    if api_key:
                        llm_kwargs["api_key"] = api_key
                    if base_url:
                        llm_kwargs["base_url"] = base_url

                    llm = ChatOpenAI(**llm_kwargs)
                    messages = []
                    if system_prompt:
                        from langchain_core.messages import SystemMessage

                        messages.append(SystemMessage(content=system_prompt))

                    existing = state.get("messages", [])
                    if not existing:
                        user_input = state.get("user_input", "")
                        if user_input:
                            from langchain_core.messages import HumanMessage

                            messages.append(HumanMessage(content=user_input))
                    else:
                        messages.extend(existing)

                    response = await llm.ainvoke(messages)
                    return {"messages": [*existing, response]}
                except ImportError:
                    logger.warning("langchain_openai not available, using mock LLM")
                    return {"messages": [*state.get("messages", []), {"content": "mock response"}]}
                except Exception as e:
                    logger.error(f"LLM node error: {e}")
                    return {"messages": [*state.get("messages", []), {"content": f"LLM error: {e}"}]}

            return llm_node

        if node_type == "passthrough":

            async def pass_node(state: dict) -> dict:
                return state

            return pass_node

        if node_type == "tool":
            tool_name = node_def.get("tool_name", "")
            tools_registry = node_def.get("_tools_registry") or {}

            async def tool_node(state: dict) -> dict:
                tool_fn = tools_registry.get(tool_name)
                if tool_fn is None:
                    logger.warning(f"Tool '{tool_name}' not found in registry")
                    return state
                try:
                    existing = state.get("messages", [])
                    user_input = state.get("user_input", "") or ""
                    result = tool_fn(user_input) if not hasattr(tool_fn, "ainvoke") else await tool_fn.ainvoke({"input": user_input})
                    from langchain_core.messages import ToolMessage

                    tool_msg = ToolMessage(content=str(result), tool_call_id=f"tc_{tool_name}")
                    return {"messages": [*existing, tool_msg]}
                except Exception as e:
                    logger.error(f"Tool '{tool_name}' error: {e}")
                    return state

            return tool_node

        async def unknown_node(state: dict) -> dict:
            logger.warning(f"Unknown node type: {node_type}")
            return state

        return unknown_node