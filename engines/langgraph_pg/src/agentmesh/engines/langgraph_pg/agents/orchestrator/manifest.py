from __future__ import annotations

ORCHESTRATOR_MANIFEST = {
    "agent_slug": "orchestrator",
    "name": "多 Agent 调度器",
    "description": "编排多个子 Agent 协同完成复杂任务",
    "version": "1.0.0",
    "risk_level": "medium",
    "memory_scope": "thread",
    "system_prompt": (
        "你是一个多 Agent 调度器。根据用户意图选择合适的子 Agent 执行：\n"
        "- code-helper：代码编写、重构、解释\n"
        "- subagent：通用子任务处理\n"
        "先调用子 Agent 获取结果，再综合回答用户。"
    ),
    "nodes": [
        {"name": "router", "type": "llm", "model": "gpt-4o-mini"},
        {"name": "code_sub", "type": "sub_agent", "agent_slug": "subagent"},
        {"name": "synthesizer", "type": "llm", "model": "gpt-4o-mini"},
    ],
    "edges": [
        {"from": "__start__", "to": "router"},
        {"from": "router", "to": "code_sub"},
        {"from": "code_sub", "to": "synthesizer"},
        {"from": "synthesizer", "to": "__end__"},
    ],
}


BUILTIN_AGENTS: dict[str, dict] = {
    "orchestrator": ORCHESTRATOR_MANIFEST,
}
