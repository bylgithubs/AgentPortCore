from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class WorkingMemory:
    """工作记忆：当前会话的最近消息 + 关键事实快照。

    持久化复用现有 DagCheckpoint 机制，不新增存储。
    """

    conversation_thread_id: str
    recent_messages: deque[dict[str, Any]] = field(default_factory=deque)
    key_facts: list[str] = field(default_factory=list)
    max_messages: int = 30

    def add_message(self, role: str, content: str, **extra: Any) -> None:
        self.recent_messages.append({"role": role, "content": content, **extra})
        while len(self.recent_messages) > self.max_messages:
            self.recent_messages.popleft()

    def add_fact(self, fact: str) -> None:
        if fact and fact not in self.key_facts:
            self.key_facts.append(fact)

    def snapshot(self) -> dict[str, Any]:
        return {
            "conversation_thread_id": self.conversation_thread_id,
            "recent_messages": list(self.recent_messages),
            "key_facts": list(self.key_facts),
            "max_messages": self.max_messages,
        }

    @classmethod
    def from_snapshot(cls, data: dict[str, Any]) -> "WorkingMemory":
        wm = cls(conversation_thread_id=data.get("conversation_thread_id", ""))
        wm.recent_messages = deque(data.get("recent_messages", []))
        wm.key_facts = list(data.get("key_facts", []))
        wm.max_messages = int(data.get("max_messages", 30))
        return wm


class WorkingMemoryAssembler:
    """工作记忆组装器：将 Core Memory + 摘要 + 最近消息拼装为 LLM 上下文。"""

    def assemble(
        self,
        *,
        core_memory: list[str] | None = None,
        session_summary: str | None = None,
        working_memory: WorkingMemory | None = None,
        system_prompt: str | None = None,
        max_tokens: int = 4000,
    ) -> list[dict[str, str]]:
        """组装最终给 LLM 的消息列表。

        顺序：system(含 core memory) → 摘要 → 最近消息。
        """
        messages: list[dict[str, str]] = []

        system_content = system_prompt or ""
        if core_memory:
            core_block = "\n".join(f"- {f}" for f in core_memory if f)
            if core_block:
                system_content = f"{system_content}\n\n[Core Memory]\n{core_block}".strip()

        if system_content:
            messages.append({"role": "system", "content": system_content})

        if session_summary:
            messages.append({"role": "system", "content": f"[Session Summary]\n{session_summary}"})

        if working_memory:
            for msg in working_memory.recent_messages:
                role = msg.get("role", "user")
                content = msg.get("content", "")
                if content:
                    messages.append({"role": role, "content": content})

        return messages