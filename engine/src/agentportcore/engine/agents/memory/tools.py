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
                agent_slug=self._uid,
                query=query,
                memory_type=memory_type,
                top_k=top_k,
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
                agent_slug=self._uid,
                action=action,
                payload=payload,
            )
            return {"success": True, "result": result}
        except Exception as exc:
            logger.debug(f"memory_update tool failed: {exc}")
            return {"success": False, "error": str(exc)}


class MemoryTimeTravelTool:
    """记忆回溯工具：查询某时刻的记忆状态。"""

    name = "memory_time_travel"
    description = "回溯到指定时间点，查看当时的记忆状态"

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def run(self, memory_type: str, at_time: str) -> dict[str, Any]:
        try:
            from agentportcore.engine.application import deps
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from sqlalchemy import text

            db = get_database()
            async with db.read_session(uid=self._uid) as session:
                if memory_type == "semantic":
                    sql = text(
                        """
                        SELECT id, value AS content, quality_score, valid_from, valid_to, created_at
                        FROM agent_memory_entries
                        WHERE is_archived = FALSE AND created_at <= :at_time
                        ORDER BY created_at DESC
                        LIMIT 50
                        """
                    )
                elif memory_type == "procedural":
                    sql = text(
                        """
                        SELECT id, name, content, trigger, created_at
                        FROM agent_procedural_entries
                        WHERE is_archived = FALSE AND created_at <= :at_time
                        ORDER BY created_at DESC
                        LIMIT 50
                        """
                    )
                else:
                    return {"success": False, "error": f"unsupported memory_type: {memory_type}"}

                result = await session.execute(sql, {"at_time": at_time})
                rows = [dict(r) for r in result.mappings().all()]
                return {"success": True, "memories": rows}
        except Exception as exc:
            logger.debug(f"memory_time_travel tool failed: {exc}")
            return {"success": False, "error": str(exc)}


class MemoryDiffTool:
    """记忆差异对比工具：比较两个时间点的记忆差异。"""

    name = "memory_diff"
    description = "对比两个时间点之间记忆的变化（新增/修改/删除）"

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def run(self, memory_type: str, from_time: str, to_time: str) -> dict[str, Any]:
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from sqlalchemy import text

            db = get_database()
            async with db.read_session(uid=self._uid) as session:
                table_map = {
                    "semantic": "agent_memory_entries",
                    "procedural": "agent_procedural_entries",
                    "episodic": "episodic_memory_entries",
                }
                table = table_map.get(memory_type)
                if not table:
                    return {"success": False, "error": f"unsupported memory_type: {memory_type}"}

                content_col = "value AS content" if memory_type == "semantic" else "content"
                added_sql = text(
                    f"""
                    SELECT id, {content_col}, created_at
                    FROM {table}
                    WHERE created_at > :from_time AND created_at <= :to_time
                    ORDER BY created_at ASC
                    """
                )
                result = await session.execute(
                    added_sql, {"from_time": from_time, "to_time": to_time}
                )
                added = [dict(r) for r in result.mappings().all()]

                archived_sql = text(
                    f"""
                    SELECT id, {content_col}, updated_at
                    FROM {table}
                    WHERE is_archived = TRUE AND updated_at > :from_time AND updated_at <= :to_time
                    ORDER BY updated_at ASC
                    """
                )
                result = await session.execute(
                    archived_sql, {"from_time": from_time, "to_time": to_time}
                )
                archived = [dict(r) for r in result.mappings().all()]

                return {
                    "success": True,
                    "added": added,
                    "archived": archived,
                    "added_count": len(added),
                    "archived_count": len(archived),
                }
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