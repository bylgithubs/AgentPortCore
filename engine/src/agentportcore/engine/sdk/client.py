from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agentportcore.engine.application import deps
from agentportcore.engine.application.use_cases import run_service

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class AgentPortCoreClient:
    """AgentPortCore 公共 Python SDK 客户端

    面向外部用户的稳定 typed API 门面。
    内部消费 domain ports（通过 application/deps），
    不直接暴露 SQLAlchemy / LangChain 等内部类型。

    用法::

        client = AgentPortCoreClient()

        run_id = await client.chat(
            uid="user_001",
            agent_slug="researcher",
            message="研究 LangGraph 的核心特性",
        )

        run = await client.get_run(run_id)
        runs = await client.list_runs(thread_id=run["conversation_thread_id"])
    """

    def __init__(self) -> None:
        self.run_repository = deps.run_repository
        self.message_repository = deps.message_repository
        self.event_bus = deps.event_bus
        self.agent_registry = deps.agent_registry
        self.llm_gateway = deps.llm_gateway

    async def chat(
        self,
        *,
        uid: str,
        agent_slug: str,
        message: str,
        thread_id: str | None = None,
        project_id: int | None = None,
        agent_context: dict[str, Any] | None = None,
        plan_type: str | None = None,
        plan_data: dict[str, Any] | None = None,
    ) -> str:
        """创建 chat run 并提交执行

        Returns:
            run_id (str) — 新创建的 Run ID
        """
        result = await run_service.create_chat_run(
            uid=uid,
            agent_slug=agent_slug,
            message=message,
            thread_id=thread_id,
            project_id=project_id,
            agent_context=agent_context,
            plan_type=plan_type,
            plan_data=plan_data,
        )
        return result.run_id

    async def create_thread(
        self,
        *,
        uid: str,
        project_id: int | None = None,
        title: str | None = None,
    ) -> str:
        """创建新的对话线程

        Returns:
            thread_id (str)
        """
        return await run_service.create_conversation(uid=uid, project_id=project_id, title=title)

    async def get_run(self, run_id: str) -> dict | None:
        """查询 Run 详情"""
        return await run_service.get_run(run_id)

    async def cancel_run(self, run_id: str) -> bool:
        """取消正在执行的 Run"""
        return await run_service.cancel_run(run_id)

    async def list_runs(self, thread_id: str) -> list[dict]:
        """列出某线程的所有 Run"""
        return await run_service.list_runs_by_thread(thread_id)

    async def list_messages(self, thread_id: str) -> list[dict]:
        """列出某线程的所有消息"""
        return await run_service.list_messages(thread_id)

    async def list_agents(self, capability: str | None = None) -> list[dict]:
        """发现可用 Agent

        Args:
            capability: 可选，按能力过滤
        """
        if capability:
            agents = await self.agent_registry.discover(capability)
        else:
            agents = await self.agent_registry.list_marketplace({})
        return [self._agent_to_dict(a) for a in agents]

    async def get_agent(self, agent_slug: str) -> dict | None:
        """查询单个 Agent"""
        agent = await self.agent_registry.get(agent_slug)
        return self._agent_to_dict(agent) if agent else None

    async def health(self) -> dict[str, Any]:
        """系统健康检查"""
        return await self.llm_gateway.health_check()

    async def subscribe(
        self,
        run_id: str,
        event_types: list[str] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """订阅 Run 的实时事件流

        这是一个 async generator，可直接 async for 消费。
        底层走 EventBusPort.subscribe(run_id) 的 run 维度事件流。

        Args:
            run_id: 目标 Run ID
            event_types: 可选，仅消费指定类型的事件（默认全部）
        """
        allowed = set(event_types) if event_types else None
        async for event in self.event_bus.subscribe(run_id):
            if allowed is None or event.get("event_type") in allowed:
                yield event

    @staticmethod
    def _agent_to_dict(agent: Any) -> dict:
        if agent is None:
            return {}
        if isinstance(agent, dict):
            return agent
        result = {}
        for attr in ("agent_slug", "name", "description", "capabilities", "version", "is_active"):
            if hasattr(agent, attr):
                result[attr] = getattr(agent, attr)
        return result
