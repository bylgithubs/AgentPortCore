from __future__ import annotations

CHATBOT_MANIFEST = {
    "agent_slug": "chatbot",
    "name": "Chatbot",
    "description": "通用对话 Agent，支持多轮会话",
    "version": "1.0.0",
    "risk_level": "low",
    "memory_scope": "thread",
    "system_prompt": "你是一个有帮助的 AI 助手。请简洁准确地回答用户问题。",
    "nodes": [
        {"name": "chat", "type": "llm", "model": "gpt-4o-mini"},
    ],
    "edges": [
        {"from": "__start__", "to": "chat"},
        {"from": "chat", "to": "__end__"},
    ],
    "state_schema": "DefaultChatState",
}


SUBAGENT_MANIFEST = {
    "agent_slug": "subagent",
    "name": "SubAgent",
    "description": "子 Agent 基础模板，由父 Agent dispatch",
    "version": "1.0.0",
    "risk_level": "low",
    "memory_scope": "thread",
    "system_prompt": "你是一个子 Agent，负责处理特定子任务。",
    "nodes": [
        {"name": "process", "type": "passthrough"},
    ],
    "edges": [
        {"from": "__start__", "to": "process"},
        {"from": "process", "to": "__end__"},
    ],
}


BUILTIN_AGENTS: dict[str, dict] = {
    "chatbot": CHATBOT_MANIFEST,
    "subagent": SUBAGENT_MANIFEST,
}

try:
    from agentmesh.engines.langgraph_pg.agents.orchestrator.manifest import BUILTIN_AGENTS as OA
    BUILTIN_AGENTS.update(OA)
except ImportError:
    pass
