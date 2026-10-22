"""2026 标准协议栈：AG-UI + MCP + A2A (AAIF治理框架)

三层协议模型：
  AG-UI → Agent ↔ User  (用户界面层，事件流标准化)
  A2A   → Agent ↔ Agent (协调通信层，Task协议)
  MCP   → Agent ↔ Tool  (工具数据层，Server暴露)

AgentPortCore 内部精简 + 外部标准化暴露的架构：
  内部：LangGraph StateGraph + 自研 Asyncio 调度器 + PostgreSQL 单库
  外部：通过 MCP Server / A2A Agent Card / AG-UI SSE 事件暴露所有能力
"""

from agentportcore.engine.protocol.a2a import (
    A2AAgentCard,
    A2AService,
    A2ATaskStatus,
    a2a_service,
)
from agentportcore.engine.protocol.ag_ui import (
    AGUIEvent,
    AGUITaskStatus,
    agui_event_bus,
    to_agui_event,
)
from agentportcore.engine.protocol.mcp_server import (
    MCPServerConfig,
    MCPServerManager,
    mcp_server_manager,
)

__all__ = [
    "A2AAgentCard",
    "A2AService",
    "A2ATaskStatus",
    "AGUIEvent",
    "AGUITaskStatus",
    "MCPServerConfig",
    "MCPServerManager",
    "a2a_service",
    "agui_event_bus",
    "mcp_server_manager",
    "to_agui_event",
]
