from __future__ import annotations

import json
from typing import Any

from loguru import logger


DISTILL_SYSTEM_PROMPT = """你是一个记忆蒸馏器。你的任务是从对话中提取关键信息，生成结构化的记忆条目。

输出必须是 JSON 数组，每个元素代表一条记忆：
[
  {
    "memory_type": "semantic",
    "entity": "实体名（如产品/概念/规则），可空",
    "content": "陈述句，描述该记忆的内容",
    "scope": "session | user | agent | org",
    "confidence": 0.0-1.0,
    "valid_from": "ISO 时间戳或 null",
    "valid_to": "ISO 时间戳或 null（永久记忆为 null）"
  },
  {
    "memory_type": "procedural",
    "trigger": "触发该流程的用户诉求模式",
    "content": "执行步骤描述",
    "scope": "agent"
  },
  {
    "memory_type": "episodic",
    "title": "事件标题",
    "content": "事件详情：诉求+过程+结果",
    "scene_tags": ["标签1", "标签2"],
    "outcome": "success | failure | partial"
  }
]

规则：
1. 只提取重要、可复用的信息，忽略闲聊
2. 每条记忆必须完整、可独立理解
3. 不要重复相同内容
4. 置信度低于 0.3 的不输出
"""


class MemoryDistiller:
    """从对话/工具调用中蒸馏语义、过程、情景记忆。

    使用 LLM 结构化抽取，失败时降级为关键词启发式抽取。
    """

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def distill(
        self,
        *,
        conversation: list[dict[str, str]],
        run_id: str | None = None,
        agent_slug: str | None = None,
    ) -> list[dict[str, Any]]:
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        if not settings.memory_distiller_enabled:
            return []

        try:
            memories = await self._distill_with_llm(conversation, agent_slug)
        except Exception as exc:
            logger.debug(f"LLM distillation failed, fallback to heuristic: {exc}")
            memories = self._distill_heuristic(conversation)

        valid: list[dict[str, Any]] = []
        for m in memories:
            if m.get("confidence", 1.0) >= 0.3 and m.get("content"):
                valid.append(m)
        return valid

    async def distill_semantic(
        self, *, conversation: list[dict[str, str]], **kwargs: Any
    ) -> list[dict[str, Any]]:
        """从对话中提取语义记忆（事实/偏好）。"""
        all_mem = await self.distill(conversation=conversation, **kwargs)
        return [m for m in all_mem if m.get("memory_type") == "semantic"]

    async def distill_episodic(
        self, *, conversation: list[dict[str, str]], **kwargs: Any
    ) -> list[dict[str, Any]]:
        """从对话中提取情景记忆（事件）。"""
        all_mem = await self.distill(conversation=conversation, **kwargs)
        return [m for m in all_mem if m.get("memory_type") == "episodic"]

    async def distill_procedural(
        self, *, conversation: list[dict[str, str]], **kwargs: Any
    ) -> list[dict[str, Any]]:
        """从对话中提取过程记忆（执行套路）。"""
        all_mem = await self.distill(conversation=conversation, **kwargs)
        return [m for m in all_mem if m.get("memory_type") == "procedural"]

    async def _distill_with_llm(
        self,
        conversation: list[dict[str, str]],
        agent_slug: str | None,
    ) -> list[dict[str, Any]]:
        from agentportcore.engine.application import deps
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        model = settings.memory_distill_llm_model or settings.default_llm_model
        llm = deps.llm_gateway

        user_content = "\n".join(
            f"[{m.get('role', 'user')}] {m.get('content', '')}"
            for m in conversation[-20:]
        )

        response = await llm.chat(
            messages=[
                {"role": "system", "content": DISTILL_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            model=model,
            temperature=0.2,
        )

        from agentportcore.engine.agents.memory._llm_text import extract_llm_text

        text = extract_llm_text(response).strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
        parsed = json.loads(text)
        if not isinstance(parsed, list):
            return []
        return parsed

    @staticmethod
    def _distill_heuristic(conversation: list[dict[str, str]]) -> list[dict[str, Any]]:
        memories: list[dict[str, Any]] = []
        for msg in conversation:
            content = msg.get("content", "")
            if len(content) < 20:
                continue
            if any(k in content for k in ["总结", "结论", "所以", "因此", "必须", "不要"]):
                memories.append({
                    "memory_type": "semantic",
                    "entity": None,
                    "content": content[:500],
                    "scope": "user",
                    "confidence": 0.5,
                    "valid_from": None,
                    "valid_to": None,
                })
        return memories


memory_distiller = MemoryDistiller()