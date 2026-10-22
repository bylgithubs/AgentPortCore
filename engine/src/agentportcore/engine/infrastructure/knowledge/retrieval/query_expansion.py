from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class ExpandedQuery:
    original: str
    rewrites: list[str] = field(default_factory=list)
    sub_questions: list[str] = field(default_factory=list)
    hyde_document: str | None = None
    strategy: str = "none"

    def all_queries(self) -> list[str]:
        queries = [self.original]
        for q in self.rewrites:
            if q not in queries:
                queries.append(q)
        for q in self.sub_questions:
            if q not in queries:
                queries.append(q)
        return queries


_QUERY_REWRITE_PROMPT = """You are a query rewriting expert. Given the following user query, generate {n} alternative phrasings that would retrieve complementary information from a knowledge base. Each rewrite should capture a different aspect or angle of the original query.

Original Query: {query}

Return exactly {n} rewrite queries, one per line, numbered as:
1. ...
2. ...
..."""

_SUBQUESTION_PROMPT = """You are a query decomposition expert. Given a complex user query, break it down into {n} independent sub-questions that can each be answered separately from a knowledge base. Each sub-question should be self-contained and focused on a single piece of information.

Original Query: {query}

Return exactly {n} sub-questions, one per line, numbered as:
1. ...
2. ...
..."""

_HYDE_PROMPT = """You are a helpful assistant. Write a concise, factual answer to the following query as if it were a paragraph from a reference document. Use generic knowledge but do NOT invent specific facts, numbers, or citations that are not commonly known. Keep it under 200 words.

Query: {query}

Hypothetical Document:"""


async def _call_llm(prompt: str, *, timeout: float = 15.0) -> str | None:
    try:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        provider_name = getattr(s, "default_llm_provider", "openai")

        llm_cls: Any = None
        kwargs: dict[str, Any] = {"timeout": timeout}

        provider_cfg = getattr(s, "llm_providers", {}).get(provider_name, {})
        if not isinstance(provider_cfg, dict):
            provider_cfg = {}

        api_key = provider_cfg.get("api_key")
        base_url = provider_cfg.get("base_url")

        model_name = getattr(s, "query_expansion_model", None) or getattr(
            s, "default_llm_model", None
        ) or "gpt-4o-mini"

        if provider_name in ("dashscope", "qwen", "aliyun"):
            try:
                from langchain_community.chat_models.tongyi import ChatTongyi

                llm_cls = ChatTongyi
                api_key = api_key or __import__("os").environ.get("DASHSCOPE_API_KEY")
            except ImportError:
                llm_cls = None
        elif provider_name in ("ollama",):
            try:
                from langchain_community.chat_models import ChatOllama

                llm_cls = ChatOllama
                kwargs["base_url"] = base_url or "http://localhost:11434"
            except ImportError:
                llm_cls = None
        else:
            try:
                from langchain_openai import ChatOpenAI

                llm_cls = ChatOpenAI
                kwargs["api_key"] = api_key or __import__("os").environ.get("OPENAI_API_KEY")
                if base_url:
                    kwargs["base_url"] = base_url
            except ImportError:
                llm_cls = None

        if llm_cls is None:
            return None

        kwargs["model"] = model_name
        kwargs["temperature"] = 0.3

        llm = llm_cls(**kwargs)
        try:
            resp = await asyncio.wait_for(
                llm.ainvoke([{"role": "user", "content": prompt}]), timeout=timeout
            )
            content = getattr(resp, "content", str(resp))
            if isinstance(content, str):
                return content.strip()
            if isinstance(content, list):
                return "".join(str(c.get("text", "")) for c in content).strip()
            return str(content).strip()
        except Exception as exc:
            logger.debug(f"query expansion LLM call failed: {exc}")
            return None
    except Exception as exc:
        logger.debug(f"query expansion LLM setup failed: {exc}")
        return None


def _parse_numbered_list(text: str) -> list[str]:
    if not text:
        return []
    lines = text.strip().split("\n")
    results: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped[0].isdigit() and ". " in stripped[:6]:
            content = stripped.split(". ", 1)[1] if ". " in stripped[:6] else stripped
            content = content.strip().rstrip(".").strip()
            if content and len(content) > 2:
                results.append(content)
        elif stripped.startswith("- ") or stripped.startswith("* "):
            content = stripped[2:].strip().rstrip(".").strip()
            if content and len(content) > 2:
                results.append(content)
    return results


async def expand_query(
    query: str,
    *,
    enable_rewrites: bool = True,
    enable_subquestions: bool = True,
    enable_hyde: bool = True,
    num_rewrites: int = 3,
    num_subquestions: int = 2,
    min_query_length: int = 12,
) -> ExpandedQuery:
    import hashlib as _hl
    import json as _j

    _settings = None
    try:
        from agentportcore.engine.config.settings import get_settings

        _settings = get_settings()
    except Exception:
        _settings = None

    _cache_enabled = bool(getattr(_settings, "knowledge_query_expansion_cache_enabled", False))
    _cache_ttl = int(getattr(_settings, "knowledge_query_expansion_cache_ttl", 3600))
    _normalized = query.lower().strip()[:200]
    _cache_key = f"orchk:qe:{_hl.sha256(_normalized.encode()).hexdigest()[:24]}"

    if _cache_enabled:
        try:
            from agentportcore.engine.infrastructure.knowledge.cache import cache_enabled, get_cache

            if cache_enabled():
                _cached = await get_cache().get(_cache_key)
                if _cached and isinstance(_cached, dict):
                    return ExpandedQuery(
                        original=query,
                        rewrites=_cached.get("rewrites", []),
                        sub_questions=_cached.get("sub_questions", []),
                        hyde_document=_cached.get("hyde_document"),
                        strategy=_cached.get("strategy", "none"),
                    )
        except Exception:
            pass

    exp = ExpandedQuery(original=query, strategy="none")

    tasks: list[asyncio.Task[str | None]] = []
    task_labels: list[str] = []

    if enable_rewrites and len(query) >= min_query_length:
        prompt = _QUERY_REWRITE_PROMPT.format(n=num_rewrites, query=query)
        tasks.append(asyncio.create_task(_call_llm(prompt)))
        task_labels.append("rewrites")

    if enable_subquestions and len(query) >= min_query_length and _looks_complex(query):
        prompt = _SUBQUESTION_PROMPT.format(n=num_subquestions, query=query)
        tasks.append(asyncio.create_task(_call_llm(prompt)))
        task_labels.append("subquestions")

    if enable_hyde:
        prompt = _HYDE_PROMPT.format(query=query)
        tasks.append(asyncio.create_task(_call_llm(prompt)))
        task_labels.append("hyde")

    if not tasks:
        return exp

    results = await asyncio.gather(*tasks, return_exceptions=True)

    for label, res in zip(task_labels, results, strict=False):
        if isinstance(res, Exception):
            logger.debug(f"query expansion {label} failed: {res}")
            continue
        if res is None:
            continue
        if label == "rewrites":
            exp.rewrites = _parse_numbered_list(res)[:num_rewrites]
        elif label == "subquestions":
            exp.sub_questions = _parse_numbered_list(res)[:num_subquestions]
        elif label == "hyde":
            exp.hyde_document = res if len(res) > 20 else None

    num_expansions = len(exp.rewrites) + len(exp.sub_questions)
    if num_expansions > 0:
        if exp.hyde_document:
            exp.strategy = "full"
        else:
            exp.strategy = "rewrite_only"
    elif exp.hyde_document:
        exp.strategy = "hyde_only"

    logger.debug(
        f"query expansion: rewrites={len(exp.rewrites)}, subquestions={len(exp.sub_questions)}, hyde={'yes' if exp.hyde_document else 'no'}"
    )

    if _cache_enabled and exp.strategy != "none":
        try:
            from agentportcore.engine.infrastructure.knowledge.cache import cache_enabled, get_cache

            if cache_enabled():
                await get_cache().set(
                    _cache_key,
                    {
                        "rewrites": exp.rewrites,
                        "sub_questions": exp.sub_questions,
                        "hyde_document": exp.hyde_document,
                        "strategy": exp.strategy,
                    },
                    ttl=_cache_ttl,
                )
        except Exception:
            pass

    return exp


def _looks_complex(query: str) -> bool:
    q = query.strip()
    if len(q) > 60:
        return True
    if " and " in q.lower() or " plus " in q.lower() or " together " in q.lower():
        return True
    if "?" in q and q.count("?") >= 2:
        return True
    if any(w in q.lower() for w in ["compare", "contrast", "difference between", "vs", "versus"]):
        return True
    if any(w in q.lower() for w in ["how does", "why does", "what is the relationship", "which is better"]):
        return True
    return False