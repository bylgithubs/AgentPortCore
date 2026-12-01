"""DeepAgents 深度 Agent Framework 集成 — 双核心端口-适配器架构 (DCPAA) Layer 1 领域核心动态域增强。

DeepAgents SDK (v0.7.29) 提供:
  - create_deep_agent: 主入口，构建 LangGraph CompiledStateGraph
  - SubAgent: 声明式子 agent TypedDict (name/description/tools/middleware)
  - AsyncSubAgent: 远程 Agent Protocol 后台子 agent (launch/check/update/cancel)
  - Middleware: MemoryMiddleware / FilesystemMiddleware / RubricMiddleware / SubAgentMiddleware

集成位置: Dynamic Core (domain/dynamic/services) —
  SemanticPortImpl L4 级分解后，把 subtasks 映射为 SubAgent 分发给 deep agent；
  执行通过 LangGraph ainvoke + asyncio.wait_for 超时控制；
  失败时优雅 fallback 到 wave 并行模式。

设计模式: 适配器 + lazy import —
  DeepAgentsUnavailableError 在 deepagents 包尚未安装时被抛出，
  但代码结构不影响其他模块。模型配置从 Settings.default_llm_provider 获取。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from loguru import logger


class DeepAgentsUnavailableError(RuntimeError):
    """deepagents SDK 未安装时的 fallback 错误。

    安装方式: uv add deepagents==0.7.29
    """


def _import_deepagents():
    try:
        import deepagents  # type: ignore

        return deepagents
    except ImportError as e:
        raise DeepAgentsUnavailableError("deepagents SDK 未安装。运行: uv add deepagents==0.7.29") from e


_LANGCHAIN_SUPPORTED_PROVIDERS = frozenset({
    "openai", "anthropic", "google_genai", "ollama",
    "google_vertexai", "xai", "groq", "mistralai", "cohere",
    "together", "perplexity", "fireworks", "litellm", "nvidia",
})


def _resolve_model_str() -> str | None:
    try:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        providers = s.llm_providers
        candidates = [s.default_llm_provider] + [p for p in providers if p != s.default_llm_provider]

        for provider in candidates:
            if provider not in _LANGCHAIN_SUPPORTED_PROVIDERS:
                continue
            cfg = providers.get(provider)
            if cfg is None:
                continue
            model_name = getattr(cfg, "model", None) or getattr(cfg, "default_model", None)
            api_key = getattr(cfg, "api_key", None)
            has_key = (api_key is not None) and (
                not hasattr(api_key, "get_secret_value") or bool(api_key.get_secret_value())
            )
            if model_name and has_key:
                return f"{provider}:{model_name}"
    except Exception as exc:
        logger.debug(f"deepagents _resolve_model_str failed: {exc}")
    return None


def _build_subagents(subtasks: list[dict[str, Any]], agents: list[dict[str, Any]], da_module: Any) -> list[Any]:
    """将 subtasks + agents 映射为 DeepAgents SubAgent TypedDict 列表。"""
    subagents: list[Any] = []

    for i, sub in enumerate(subtasks):
        name = (
            sub.get("name")
            or sub.get("id")
            or sub.get("role")
            or f"subtask_{i}"
        )
        description = sub.get("description") or sub.get("task") or sub.get("prompt") or ""
        if not description:
            continue

        spec: dict[str, Any] = {
            "name": str(name)[:64],
            "description": str(description)[:500],
        }

        sub_agent = next(
            (a for a in agents if a.get("id") == name or a.get("name") == name or a.get("slug") == name),
            None,
        )
        if sub_agent:
            tools = sub_agent.get("tools")
            if tools:
                spec["tools"] = tools
            model_override = sub_agent.get("model")
            if model_override:
                spec["model"] = model_override

        subagents.append(da_module.SubAgent(**spec))

    if not subagents:
        generic = da_module.SubAgent(
            name="worker",
            description="Execute delegated subtasks and return structured results.",
        )
        subagents.append(generic)

    return subagents


def _build_async_subagents(agents: list[dict[str, Any]]) -> list[Any]:
    """提取标记为 async_remote 的 agent 为 AsyncSubAgent TypedDict。

    AsyncSubAgent 在远程 Agent Protocol 服务器上作为后台任务执行，
    主 agent 可以 launch/check/update/cancel 这些后台任务。

    agent spec 字段:
      async_remote: True  — 标记为远程后台 agent
      graph_id:      必填  — 远程 Agent Protocol 注册的 graph ID
      url:           可选  — 远程服务器 URL (LangGraph Platform 可省略)
      headers:       可选  — 认证 header
      mode:          可选  — 'isolated' | 'fork'，默认 'isolated'
    """
    remote: list[Any] = []
    for agent in agents:
        if not agent.get("async_remote"):
            continue
        graph_id = agent.get("graph_id") or agent.get("id") or agent.get("slug")
        if not graph_id:
            logger.debug(f"AsyncSubAgent '{agent.get('name')}' missing graph_id, skipping")
            continue
        desc = agent.get("description") or agent.get("name") or graph_id
        spec: dict[str, Any] = {
            "name": str(agent.get("name") or graph_id)[:64],
            "description": str(desc)[:500],
            "graph_id": str(graph_id)[:128],
        }
        if agent.get("url"):
            spec["url"] = str(agent["url"])
        if agent.get("headers"):
            spec["headers"] = dict(agent["headers"])
        if agent.get("mode") in ("isolated", "fork"):
            spec["mode"] = agent["mode"]
        remote.append(spec)
    return remote


class DeepAgentsOrchestrator:
    """DeepAgents 深度编排器 — 封装 deepagents SDK，接入 Dynamic Core 编排链。

    用法:
      da = DeepAgentsOrchestrator()
      result = await da.run_deep_agent_loop(
          user_input="全栈系统设计",
          subtasks=[...],
          agents=[...],
      )
    """

    def __init__(self, auto_install_fallback: bool = True) -> None:
        self._available = True
        self._da_module: Any = None
        try:
            self._da_module = _import_deepagents()
        except DeepAgentsUnavailableError:
            if auto_install_fallback:
                self._available = False
            else:
                raise

    @property
    def is_available(self) -> bool:
        return self._available

    async def run_deep_agent_loop(
        self,
        user_input: str,
        subtasks: list[dict[str, Any]],
        agents: list[dict[str, Any]],
        max_depth: int = 5,
        timeout_s: float = 120.0,
    ) -> dict[str, Any]:
        """运行 DeepAgents 深度 Agent Loop。

        真正调用 deepagents.create_deep_agent 构建 LangGraph，ainvoke 执行。
        任何失败（无 LLM 配置、超时、SDK 异常）都优雅 fallback 到 wave 并行。
        """
        if not self._available:
            return self._fallback_result(user_input, subtasks, agents, reason="sdk_unavailable")

        da = self._da_module or _import_deepagents()

        model_str = _resolve_model_str()
        if not model_str:
            logger.warning("deepagents_adapter: no LLM model configured, fallback to wave parallel")
            return self._fallback_result(user_input, subtasks, agents, reason="no_model_config")

        subagents_list = _build_subagents(subtasks, agents, da)
        async_remote_list = _build_async_subagents(agents)
        start = time.monotonic()

        middleware: tuple[Any, ...] = ()
        if async_remote_list:
            try:
                from deepagents.middleware.async_subagents import (
                    AsyncSubAgentMiddleware,
                )

                middleware = (
                    AsyncSubAgentMiddleware(async_subagents=async_remote_list),
                )
                logger.info(
                    f"deepagents_adapter: registered {len(async_remote_list)} AsyncSubAgent(s): "
                    f"{[a.get('name', '?') for a in async_remote_list]}"
                )
            except Exception as exc:
                logger.warning(f"deepagents_adapter: AsyncSubAgentMiddleware init failed: {exc}")
                async_remote_list = []

        try:
            graph = da.create_deep_agent(
                model=model_str,
                system_prompt=(
                    "You are a DeepAgent orchestrator for AgentPortCore's dynamic core. "
                    f"Max planning depth: {max_depth}. Decompose and delegate using available subagents."
                    + (
                        " Remote async subagents available for background tasks."
                        if async_remote_list
                        else ""
                    )
                ),
                subagents=subagents_list,
                middleware=middleware,
                debug=False,
            )

            config: dict[str, Any] = {
                "configurable": {
                    "thread_id": f"da_{int(time.time() * 1000)}",
                    "max_depth": max_depth,
                }
            }

            result_state = await asyncio.wait_for(
                graph.ainvoke({"messages": [{"role": "user", "content": user_input}]}, config),
                timeout=timeout_s,
            )

            elapsed = time.monotonic() - start
            messages = result_state.get("messages", []) if isinstance(result_state, dict) else []
            final_text = ""
            if messages:
                last = messages[-1]
                if hasattr(last, "content"):
                    final_text = str(last.content)[:2000]
                elif isinstance(last, dict):
                    final_text = str(last.get("content", ""))[:2000]

            return {
                "status": "ok",
                "engine": "deepagents",
                "deepagents_available": True,
                "subtasks_processed": len(subtasks),
                "subagents_registered": len(subagents_list),
                "async_subagents_registered": len(async_remote_list),
                "max_depth": max_depth,
                "timeout_s": timeout_s,
                "elapsed_s": round(elapsed, 3),
                "final_output": final_text,
                "graph_nodes": list(graph.nodes.keys()) if hasattr(graph, "nodes") else [],
                "tasks": [
                    {"role": s.get("name", "?"), "description": s.get("description", "")[:100]}
                    for s in subagents_list
                ],
                "async_remote_tasks": [
                    {"name": a.get("name"), "graph_id": a.get("graph_id"), "url": a.get("url")}
                    for a in async_remote_list
                ] if async_remote_list else [],
            }

        except TimeoutError:
            elapsed = time.monotonic() - start
            logger.warning(
                f"deepagents_adapter: timed out after {timeout_s}s (elapsed={elapsed:.1f}s), fallback"
            )
            return self._fallback_result(
                user_input, subtasks, agents, reason=f"timeout_after_{timeout_s}s"
            )
        except Exception as exc:
            logger.warning(f"deepagents_adapter SDK error: {type(exc).__name__}: {exc}, fallback")
            return self._fallback_result(
                user_input, subtasks, agents, reason=f"sdk_error:{type(exc).__name__}"
            )

    @staticmethod
    def _fallback_result(
        user_input: str,
        subtasks: list[dict[str, Any]],
        agents: list[dict[str, Any]],
        reason: str,
    ) -> dict[str, Any]:
        return {
            "status": "fallback",
            "engine": "langgraph_wave_parallel",
            "deepagents_available": False,
            "fallback_reason": reason,
            "note": (
                f"deepagents SDK unavailable or misconfigured ({reason}). "
                "Degraded to LangGraph Wave parallel. "
                "Install: uv add deepagents==0.7.29"
            ),
            "subtasks_count": len(subtasks),
            "agents_count": len(agents),
        }


_instance: DeepAgentsOrchestrator | None = None


def get_deep_agents_orchestrator() -> DeepAgentsOrchestrator:
    """全局 DeepAgentsOrchestrator 单例。"""
    global _instance
    if _instance is None:
        _instance = DeepAgentsOrchestrator()
    return _instance
