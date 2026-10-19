from __future__ import annotations

from typing import Any


BUILTIN_AGENTS: dict[str, dict[str, Any]] = {
    "simple-chat": {
        "agent_slug": "simple-chat",
        "name": "简单对话助手",
        "description": "基于 LangChain 的轻量对话 Agent，无工具调用能力",
        "capabilities": ["chat", "summarize", "translate"],
        "system_prompt": "你是一个友好的 AI 助手。请用简洁、准确的方式回答用户问题。",
        "tools": [],
        "memory_scope": "thread",
        "risk_level": 0,
        "version": "1.0.0",
    },
    "code-helper": {
        "agent_slug": "code-helper",
        "name": "代码助手",
        "description": "帮助编写、重构和解释代码",
        "capabilities": ["code_write", "code_review", "debug"],
        "system_prompt": "你是一个资深代码助手。写代码时注意可读性和最佳实践。",
        "tools": [],
        "memory_scope": "none",
        "risk_level": 0,
        "version": "1.0.0",
    },
}


def get_agent_manifest(slug: str) -> dict[str, Any] | None:
    return BUILTIN_AGENTS.get(slug)


def list_agents() -> list[dict[str, Any]]:
    return list(BUILTIN_AGENTS.values())