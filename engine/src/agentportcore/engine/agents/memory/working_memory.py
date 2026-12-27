from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class WorkingMemory:
    """单次推理周期内的临时加工黑板，推理结束自动清空。"""

    current_query: str = ""
    pending_plan: Any = None
    tool_intermediate_results: list[dict] = field(default_factory=list)

    episodic_materials: list[dict] = field(default_factory=list)
    semantic_materials: list[dict] = field(default_factory=list)
    procedural_materials: list[dict] = field(default_factory=list)
    session_summary: str = ""
    session_recent_messages: list[dict] = field(default_factory=list)
    summary_nodes: list[dict] = field(default_factory=list)
    recalled_fragments: list[dict] = field(default_factory=list)

    merged_context: str = ""
    token_budget: int = 0
    actual_tokens: int = 0


class WorkingMemoryAssembler:
    DEFAULT_TOKEN_BUDGET = 4000

    def __init__(self, token_budget: int | None = None) -> None:
        self.token_budget = token_budget or self.DEFAULT_TOKEN_BUDGET

    async def assemble(
        self,
        *,
        current_query: str,
        pending_plan: Any = None,
        tool_results: list[dict] | None = None,
        episodic: list[dict] | None = None,
        semantic: list[dict] | None = None,
        procedural: list[dict] | None = None,
        session_summary: str = "",
        recent_messages: list[dict] | None = None,
        summary_nodes: list[dict] | None = None,
        recalled_fragments: list[dict] | None = None,
    ) -> WorkingMemory:
        wm = WorkingMemory(
            current_query=current_query,
            pending_plan=pending_plan,
            tool_intermediate_results=tool_results or [],
            episodic_materials=episodic or [],
            semantic_materials=semantic or [],
            procedural_materials=procedural or [],
            session_summary=session_summary,
            session_recent_messages=recent_messages or [],
            summary_nodes=summary_nodes or [],
            recalled_fragments=recalled_fragments or [],
            token_budget=self.token_budget,
        )

        items = self._flatten_with_priority(wm)
        deduped = self._deduplicate(items)
        resolved = self._resolve_conflicts(deduped)
        wm.merged_context, wm.actual_tokens = self._trim_to_budget(resolved, self.token_budget)
        return wm

    def merge(self, items: list[dict]) -> list[dict]:
        """公开流水线：扁平化后去重 + 冲突消解，返回合并后的记忆条目。"""
        deduped = self._deduplicate(items)
        return self._resolve_conflicts(deduped)

    def trim_to_budget(self, items: list[dict], budget: int | None = None) -> tuple[str, int]:
        """公开流水线：按优先级排序后裁剪到 token 预算内，返回 (context_text, used_tokens)。"""
        return self._trim_to_budget(items, budget or self.token_budget)

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        return max(1, len(text) // 4)

    @staticmethod
    def _fingerprint(text: str) -> str:
        return hashlib.md5(text.strip().encode("utf-8")).hexdigest()[:16]

    def _flatten_with_priority(self, wm: WorkingMemory) -> list[dict]:
        items: list[dict] = []

        if wm.current_query:
            items.append({
                "priority": "current_query",
                "content": wm.current_query,
                "quality_score": 1.0,
            })

        if wm.pending_plan is not None:
            items.append({
                "priority": "pending_plan",
                "content": str(wm.pending_plan),
                "quality_score": 1.0,
            })

        for r in wm.tool_intermediate_results:
            items.append({
                "priority": "tool_result",
                "content": str(r),
                "quality_score": 0.9,
            })

        if wm.session_summary:
            items.append({
                "priority": "session_summary",
                "content": wm.session_summary,
                "quality_score": 0.8,
            })

        for msg in wm.session_recent_messages:
            items.append({
                "priority": "recent_message",
                "content": str(msg.get("content", "")),
                "role": msg.get("role", "user"),
                "quality_score": 0.7,
            })

        for node in wm.summary_nodes:
            content = node.get("summary") or node.get("content") or ""
            if not content:
                continue
            items.append({
                "priority": "summary_node",
                "content": content,
                "level": node.get("level"),
                "score": node.get("score"),
                "quality_score": node.get("score", 0.65),
            })

        for f in wm.recalled_fragments:
            items.append({
                "priority": "recalled_fragment",
                "content": str(f.get("content", "")),
                "quality_score": f.get("quality_score", 0.6),
            })

        for s in wm.semantic_materials:
            items.append({
                "priority": "semantic",
                "kind": "semantic",
                "entity": s.get("entity"),
                "valid_to": s.get("valid_to"),
                "content": s.get("content") or s.get("value") or "",
                "quality_score": s.get("quality_score", 0.5),
            })

        for e in wm.episodic_materials:
            items.append({
                "priority": "episodic",
                "kind": "episodic",
                "content": e.get("content") or e.get("summary") or "",
                "quality_score": e.get("quality_score", 0.5),
            })

        for p in wm.procedural_materials:
            items.append({
                "priority": "procedural",
                "kind": "procedural",
                "content": p.get("content") or "",
                "success_rate": (
                    p.get("success_count", 0)
                    / max(1, p.get("success_count", 0) + p.get("fail_count", 0))
                ),
                "quality_score": p.get("quality_score", 0.5),
            })

        return items

    def _deduplicate(self, items: list[dict]) -> list[dict]:
        seen: dict[str, dict] = {}
        for item in items:
            content = item.get("content") or item.get("value") or ""
            if not content:
                continue
            fp = self._fingerprint(str(content))
            if fp not in seen or item.get("quality_score", 0.5) > seen[fp].get("quality_score", 0.5):
                seen[fp] = item
        return list(seen.values())

    def _resolve_conflicts(self, items: list[dict]) -> list[dict]:
        by_entity: dict[str, list[dict]] = {}
        for item in items:
            entity = (
                item.get("entity")
                or item.get("name")
                or self._fingerprint(str(item.get("content", "")))[:16]
            )
            by_entity.setdefault(entity, []).append(item)

        resolved: list[dict] = []
        for group in by_entity.values():
            if len(group) == 1:
                resolved.append(group[0])
                continue
            if group[0].get("kind") == "procedural":
                resolved.append(max(group, key=lambda x: x.get("success_rate", x.get("quality_score", 0))))
            else:
                active = [g for g in group if g.get("valid_to") is None]
                pool = active if active else group
                resolved.append(max(pool, key=lambda x: x.get("quality_score", 0.5)))
        return resolved

    def _trim_to_budget(self, items: list[dict], budget: int) -> tuple[str, int]:
        priority_order = [
            "current_query", "pending_plan", "tool_result",
            "session_summary", "recent_message", "summary_node", "recalled_fragment",
            "semantic", "episodic", "procedural",
        ]
        by_priority: dict[str, list[dict]] = {p: [] for p in priority_order}
        for item in items:
            by_priority.setdefault(item.get("priority", "semantic"), []).append(item)

        parts: list[str] = []
        used = 0
        for p in priority_order:
            for item in sorted(by_priority[p], key=lambda x: x.get("quality_score", 0.5), reverse=True):
                block = self._format_item(item)
                block_tokens = self._estimate_tokens(block)
                if used + block_tokens > budget:
                    continue
                parts.append(block)
                used += block_tokens
        return "\n\n".join(parts), used

    @staticmethod
    def _format_item(item: dict) -> str:
        priority = item.get("priority", "semantic")
        content = item.get("content", "")
        if priority == "current_query":
            return f"[当前查询]\n{content}"
        if priority == "pending_plan":
            return f"[待执行计划]\n{content}"
        if priority == "tool_result":
            return f"[工具结果]\n{content}"
        if priority == "session_summary":
            return f"[会话摘要]\n{content}"
        if priority == "recent_message":
            role = item.get("role", "user")
            return f"[{role}]\n{content}"
        if priority == "summary_node":
            return f"[会话摘要节点]\n{content}"
        if priority == "recalled_fragment":
            return f"[召回片段]\n{content}"
        if priority == "semantic":
            entity = item.get("entity")
            prefix = f"({entity}) " if entity else ""
            return f"[语义记忆] {prefix}{content}"
        if priority == "episodic":
            return f"[情景记忆]\n{content}"
        if priority == "procedural":
            return f"[程序记忆]\n{content}"
        return content