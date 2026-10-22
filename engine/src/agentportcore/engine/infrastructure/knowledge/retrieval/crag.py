from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class ChatTurn:
    role: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ResolvedQuery:
    original: str
    resolved: str
    history_summary: str | None = None
    entities_from_history: list[str] = field(default_factory=list)
    pronouns_resolved: bool = False
    strategy_used: str = "direct"


_PRONOUN_PATTERNS = [
    r"\b(it|that|this|these|those|he|she|they|we|you|him|her|them|us|me|my|your|his|their|its)\b",
    r"(这|那|它|他|她|他们|我们|你们|这个|那个|这些|那些)",
]

_FOLLOW_UP_MARKERS = [
    "what about", "how about", "and", "also", "too", "as well",
    "what's", "what is", "tell me more", "more details",
    "那", "还有", "另外", "详细说说", "具体是",
]

_RESOLUTION_PROMPT = """You are a conversational query resolution expert. Given a chat history and the latest user query, resolve any ambiguous references (pronouns like "it", "this", "that", "he", "she", "they", "这", "那", "它") so the query becomes fully self-contained for retrieval from a knowledge base.

Chat History:
{history}

Latest Query: {query}

Instructions:
1. Replace ambiguous pronouns with the specific entities/topics they refer to from the history
2. Expand ellipses (e.g. "what about X?" → full question about X)
3. Identify 2-5 key entities mentioned in the relevant history
4. Output ONLY the resolved query followed by "||" and then the key entities separated by commas

Example Output:
resolved query text here || entity1, entity2, entity3"""

_HISTORY_SUMMARY_PROMPT = """Summarize the following chat history into a concise 1-2 sentence context blob that captures the main topics, entities, and intent trajectory. Focus on factual content, not conversational niceties.

History:
{history}

Summary:"""


def _looks_like_followup(query: str) -> bool:
    q = query.strip().lower()
    if not q or len(q) < 15:
        return True
    for marker in _FOLLOW_UP_MARKERS:
        if marker in q:
            return True
    for pat in _PRONOUN_PATTERNS:
        if re.search(pat, q, re.IGNORECASE):
            matches = re.findall(pat, q, re.IGNORECASE)
            if len(matches) >= 1:
                return True
    return False


async def _call_llm_for_resolution(prompt: str, *, timeout: float = 12.0) -> str | None:
    try:
        from agentportcore.engine.infrastructure.knowledge.retrieval.query_expansion import _call_llm

        return await _call_llm(prompt, timeout=timeout)
    except Exception as exc:
        logger.debug(f"CRAG LLM resolution failed: {exc}")
        return None


def _recent_relevant_turns(history: list[ChatTurn], query: str, max_turns: int = 5) -> list[ChatTurn]:
    if not history:
        return []

    scored: list[tuple[float, ChatTurn]] = []
    query_terms = set(query.lower().split())

    for turn in history:
        turn_terms = set(turn.content.lower().split())
        overlap = len(query_terms & turn_terms)
        score = float(overlap)
        if turn.role == "user":
            score += 0.5
        if score > 0:
            scored.append((score, turn))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = [s[1] for s in scored[:max_turns]]

    if len(top) < 2:
        recent = history[-max_turns:]
        seen_ids = {id(t) for t in top}
        for t in recent:
            if id(t) not in seen_ids:
                top.append(t)

    top.sort(key=lambda t: history.index(t))
    return top[-max_turns:]


def _format_history(turns: list[ChatTurn]) -> str:
    parts = []
    for t in turns:
        role_label = "User" if t.role == "user" else "Assistant"
        parts.append(f"{role_label}: {t.content[:300]}")
    return "\n".join(parts)


async def resolve_query_with_history(
    query: str,
    history: list[ChatTurn],
    *,
    max_history_turns: int = 5,
    enable_llm_resolution: bool = True,
    enable_summary: bool = False,
) -> ResolvedQuery:
    if not history:
        return ResolvedQuery(original=query, resolved=query, strategy_used="direct")

    relevant = _recent_relevant_turns(history, query, max_turns=max_history_turns)

    if not relevant:
        return ResolvedQuery(original=query, resolved=query, strategy_used="direct")

    if not _looks_like_followup(query):
        entities = _extract_simple_entities(relevant)
        return ResolvedQuery(
            original=query,
            resolved=query,
            entities_from_history=entities,
            strategy_used="entity_context",
        )

    if enable_llm_resolution:
        history_text = _format_history(relevant)
        prompt = _RESOLUTION_PROMPT.format(history=history_text, query=query)
        llm_output = await _call_llm_for_resolution(prompt)

        if llm_output and "||" in llm_output:
            parts = llm_output.split("||", 1)
            resolved = parts[0].strip()
            entities_raw = parts[1].strip() if len(parts) > 1 else ""
            entities = [e.strip() for e in entities_raw.split(",") if e.strip()]

            if enable_summary:
                summary_prompt = _HISTORY_SUMMARY_PROMPT.format(history=history_text)
                summary = await _call_llm_for_resolution(summary_prompt, timeout=10.0)
            else:
                summary = None

            if resolved and resolved != query:
                return ResolvedQuery(
                    original=query,
                    resolved=resolved,
                    history_summary=summary,
                    entities_from_history=entities,
                    pronouns_resolved=True,
                    strategy_used="llm_resolved",
                )

    entities = _extract_simple_entities(relevant)
    augmented = query
    if entities:
        context = " ".join(entities[:5])
        augmented = f"Regarding {context}: {query}"

    return ResolvedQuery(
        original=query,
        resolved=augmented,
        entities_from_history=entities,
        strategy_used="entity_boost",
    )


def _extract_simple_entities(turns: list[ChatTurn]) -> list[str]:
    all_text = " ".join(t.content for t in turns)
    entities: list[str] = []

    capitalized = re.findall(r"\b[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*\b", all_text)
    for c in capitalized:
        if c.lower() not in ("the", "this", "that", "with", "from", "have", "what", "when", "where", "which"):
            if c not in entities:
                entities.append(c)

    if not entities:
        words = re.findall(r"[\u4e00-\u9fa5]{2,}", all_text)
        for w in words:
            if w not in entities:
                entities.append(w)

    return entities[:8]


async def build_augmented_query(
    query: str,
    history: list[ChatTurn] | None = None,
    *,
    max_history_turns: int = 5,
    enable_llm_resolution: bool = True,
    enable_history_summary: bool = False,
) -> ResolvedQuery:
    if not history:
        return ResolvedQuery(original=query, resolved=query, strategy_used="direct")

    return await resolve_query_with_history(
        query,
        history,
        max_history_turns=max_history_turns,
        enable_llm_resolution=enable_llm_resolution,
        enable_summary=enable_history_summary,
    )