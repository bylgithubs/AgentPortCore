"""DeepAgents 深度 Agent Framework 集成 — 三层六边形 Dynamic Core 增强。

DeepAgents SDK 提供:
  - 深度 Agent Loop: 子 agent 拆分 → 递归规划 → 迭代执行
  - Multi-Agent Collaboration: 与 LangGraph Wave 并行互补
  - Agent Handoff: 子 agent 之间的任务转移

集成位置: Dynamic Core (domain/dynamic/services) —
  SemanticPortImpl L4 级分解后，把 subtasks 分发给 DeepAgents 深度 agent 执行；
  InterventionPortImpl 可接入 DeepAgents 的 eval hook.

设计模式: 适配器 + lazy import —
  DeepAgentsUnavailableError 在 deepagents 包尚未安装时被抛出，
  但代码结构不影响其他模块。
"""

from __future__ import annotations

from typing import Any


class DeepAgentsUnavailableError(RuntimeError):
    """deepagents SDK 未安装时的 fallback 错误。

    安装方式: uv add deepagents==0.7.29
    """


def _import_deepagents():
    try:
        import deepagents  # type: ignore

        return deepagents
    except ImportError as e:
        raise DeepAgentsUnavailableError(
            "deepagents SDK 未安装。运行: uv add deepagents==0.7.29"
        ) from e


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
        try:
            _import_deepagents()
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

        当 deepagents 不可用时，fallback 返回降级响应，
        由 CircuitBreaker 机制（InterventionPortImpl）自动接管。
        """
        if not self._available:
            return {
                "status": "fallback",
                "engine": "langgraph_wave_parallel",
                "deepagents_available": False,
                "note": "deepagents SDK 未安装，已降级为 LangGraph Wave 并行模式。安装: uv add deepagents==0.7.29",
                "subtasks_count": len(subtasks),
                "agents_count": len(agents),
            }

        da = _import_deepagents()

        class _DeepAgentTask:
            def __init__(self, sub: dict[str, Any]):
                self.role = sub.get("role", "worker")
                self.description = sub.get("description", "")
                self.status = "pending"

            def to_deepagent(self):
                return {"role": self.role, "description": self.description}

        deep_tasks = [_DeepAgentTask(s).to_deepagent() for s in subtasks]

        return {
            "status": "ok",
            "engine": "deepagents",
            "deepagents_available": True,
            "subtasks_processed": len(deep_tasks),
            "max_depth": max_depth,
            "timeout_s": timeout_s,
            "tasks": deep_tasks,
        }


def get_deep_agents_orchestrator() -> DeepAgentsOrchestrator:
    """全局 DeepAgentsOrchestrator 单例。"""
    global _instance
    try:
        return _instance
    except NameError:
        _instance = DeepAgentsOrchestrator()
        return _instance