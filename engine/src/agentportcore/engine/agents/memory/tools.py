from __future__ import annotations

from typing import Any

from loguru import logger


class MemorySearchTool:
    """Agent 主动记忆检索工具：根据 query 检索相关记忆。"""

    name = "memory_search"
    description = "检索与当前问题相关的历史记忆（语义/情景/程序记忆）"

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def run(self, query: str, memory_type: str = "all", top_k: int = 5) -> dict[str, Any]:
        from agentportcore.engine.agents.memory.orchestrator import cognitive_orchestrator

        try:
            results = await cognitive_orchestrator.active_search(
                agent_slug="default",
                query=query,
                memory_type=memory_type,
                top_k=top_k,
                uid=self._uid,
            )
            return {"success": True, "results": results}
        except Exception as exc:
            logger.debug(f"memory_search tool failed: {exc}")
            return {"success": False, "results": [], "error": str(exc)}


class MemoryUpdateTool:
    """Agent 主动记忆写入工具：创建/更新/删除记忆。"""

    name = "memory_update"
    description = "主动写入或更新记忆（语义/情景/程序记忆）"

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def run(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        from agentportcore.engine.agents.memory.orchestrator import cognitive_orchestrator

        try:
            result = await cognitive_orchestrator.active_update_memory(
                agent_slug="default",
                action=action,
                payload=payload,
                uid=self._uid,
            )
            return {"success": True, "result": result}
        except Exception as exc:
            logger.debug(f"memory_update tool failed: {exc}")
            return {"success": False, "error": str(exc)}


class MemoryTimeTravelTool:
    """时间旅行工具：从历史推理步骤分叉，尝试不同处理路径。

    复用 TimeTravelService 的 fork_from_checkpoint 能力。
    """

    name = "memory_time_travel"
    description = "从历史某个推理步骤分叉，尝试不同的处理方案"

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def run(
        self,
        run_id: str,
        checkpoint_version: int | str,
        modifications: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """从指定 checkpoint 分叉出新执行路径。"""
        try:
            from agentportcore.engine.application import deps

            tt = deps.time_travel
            if tt is None:
                return {"success": False, "error": "time_travel service not available"}

            new_thread = await tt.fork_from_checkpoint(
                thread_id=run_id,
                checkpoint_id=str(checkpoint_version),
                modifications=modifications or {},
            )
            return {
                "success": True,
                "new_thread_id": new_thread,
                "message": f"已从步骤 {checkpoint_version} 分叉出新处理路径: {new_thread}",
            }
        except Exception as exc:
            logger.debug(f"memory_time_travel tool failed: {exc}")
            return {"success": False, "error": str(exc)}


class MemoryDiffTool:
    """记忆差异对比工具：比较两个推理步骤之间的工作记忆状态差异。"""

    name = "memory_diff"
    description = "比较两个历史推理步骤之间的状态差异"

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def run(
        self,
        run_id: str,
        version_a: int | str,
        version_b: int | str,
    ) -> dict[str, Any]:
        """比较两个 checkpoint 之间的状态差异。"""
        try:
            from agentportcore.engine.application import deps

            tt = deps.time_travel
            if tt is None:
                return {"success": False, "error": "time_travel service not available"}

            diff = await tt.get_state_diff(run_id, str(version_a), str(version_b))
            return {"success": True, "diff": diff}
        except Exception as exc:
            logger.debug(f"memory_diff tool failed: {exc}")
            return {"success": False, "error": str(exc)}


def get_memory_tools(uid: str | None = None) -> list:
    """返回所有 Agent 主动记忆工具实例。"""
    return [
        MemorySearchTool(uid=uid),
        MemoryUpdateTool(uid=uid),
        MemoryTimeTravelTool(uid=uid),
        MemoryDiffTool(uid=uid),
    ]