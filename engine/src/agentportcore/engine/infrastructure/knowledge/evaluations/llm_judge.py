from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class LlmJudgeResult:
    faithfulness: float
    completeness: float
    relevance: float
    groundedness: float
    overall: float
    reasoning: str = ""
    per_criterion: dict[str, dict[str, Any]] = field(default_factory=dict)


_FAITHFULNESS_PROMPT = """You are an expert evaluator. Rate how faithfully the retrieved passages support the answer.

Retrieved passages:
{context}

Answer:
{answer}

Rate each criterion 1-5 (1=very poor, 5=excellent):
- faithfulness: How well does the answer stay grounded in the retrieved context? Does it avoid hallucination?
- completeness: How well does the answer cover all key aspects from the context?
- relevance: How relevant is the retrieved context to the original query?
- groundedness: How directly does each answer statement trace back to a specific passage?

Return ONLY valid JSON:
{{"faithfulness": <float 1-5>, "completeness": <float 1-5>, "relevance": <float 1-5>, "groundedness": <float 1-5>, "reasoning": "<brief explanation>"}}"""


_COMPLETENESS_PROMPT = """You are an expert evaluator. Rate how complete the retrieved passages are for answering the query.

Query: {query}

Retrieved passages:
{context}

Expected answer coverage points (if any):
{expected_points}

Rate each criterion 1-5:
- coverage: How comprehensively does the context cover the query's information needs?
- diversity: Does the context present multiple perspectives or just a single viewpoint?
- depth: Does the context provide sufficient detail or just high-level summaries?

Return ONLY valid JSON:
{{"coverage": <float 1-5>, "diversity": <float 1-5>, "depth": <float 1-5>, "reasoning": "<brief explanation>"}}"""


async def llm_judge(
    *,
    query: str,
    answer: str,
    context_chunks: list[Any],
    gateway: Any | None = None,
    model: str | None = None,
    expected_points: list[str] | None = None,
    temperature: float = 0.0,
) -> LlmJudgeResult | None:
    try:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        model = model or s.graph_extractor_model or "gpt-4o-mini"

        if gateway is None:
            from agentportcore.engine.infrastructure.llm_gateway.provider_gateway import LLMProviderGateway

            gateway = LLMProviderGateway()
    except Exception:
        return None

    context_text = "\n\n---\n\n".join(
        f"[Chunk {i + 1}]\n{getattr(c, 'content', str(c))[:800]}" for i, c in enumerate(context_chunks[:8])
    )

    messages = [
        {"role": "system", "content": "You are a strict, objective RAG evaluator. Return ONLY valid JSON."},
        {"role": "user", "content": _FAITHFULNESS_PROMPT.format(context=context_text, answer=answer)},
    ]

    try:
        response = await gateway.chat(messages, model=model, temperature=temperature, max_tokens=1024)
        raw = getattr(response, "content", str(response))
    except Exception as exc:
        from loguru import logger

        logger.warning(f"LLM judge call failed: {exc}")
        return None

    try:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            try:
                import json_repair

                data = json_repair.repair_json(raw, return_objects=True) or {}
            except Exception:
                return None

        faith = float(data.get("faithfulness", 0)) / 5.0
        complet = float(data.get("completeness", 0)) / 5.0
        relev = float(data.get("relevance", 0)) / 5.0
        ground = float(data.get("groundedness", 0)) / 5.0
        overall = round((faith + complet + relev + ground) / 4, 4)

        result = LlmJudgeResult(
            faithfulness=round(faith, 4),
            completeness=round(complet, 4),
            relevance=round(relev, 4),
            groundedness=round(ground, 4),
            overall=overall,
            reasoning=str(data.get("reasoning", ""))[:500],
        )

        if expected_points:
            expected_str = "; ".join(expected_points)
            msg2 = [
                {"role": "system", "content": "Return ONLY valid JSON."},
                {
                    "role": "user",
                    "content": _COMPLETENESS_PROMPT.format(
                        query=query, context=context_text, expected_points=expected_str
                    ),
                },
            ]
            try:
                resp2 = await gateway.chat(msg2, model=model, temperature=temperature, max_tokens=512)
                raw2 = getattr(resp2, "content", str(resp2))
                try:
                    data2 = json.loads(raw2)
                except Exception:
                    import json_repair

                    data2 = json_repair.repair_json(raw2, return_objects=True) or {}
                result.per_criterion["coverage_judge"] = {
                    "coverage": float(data2.get("coverage", 0)) / 5.0,
                    "diversity": float(data2.get("diversity", 0)) / 5.0,
                    "depth": float(data2.get("depth", 0)) / 5.0,
                    "reasoning": str(data2.get("reasoning", ""))[:300],
                }
            except Exception:
                pass

        return result
    except Exception:
        return None


async def batch_llm_judge(
    cases: list[dict[str, Any]],
    gateway: Any | None = None,
    model: str | None = None,
) -> list[LlmJudgeResult]:
    import asyncio

    sem = asyncio.Semaphore(3)

    async def _judge_one(case: dict[str, Any]) -> LlmJudgeResult | None:
        async with sem:
            return await llm_judge(
                query=case["query"],
                answer=case.get("answer", ""),
                context_chunks=case.get("context", []),
                gateway=gateway,
                model=model,
                expected_points=case.get("expected_points"),
            )

    results = await asyncio.gather(*[_judge_one(c) for c in cases])
    return [r for r in results if r is not None]


def summarize_judges(results: list[LlmJudgeResult]) -> dict[str, float]:
    if not results:
        return {}
    n = len(results)
    return {
        "avg_faithfulness": round(sum(r.faithfulness for r in results) / n, 4),
        "avg_completeness": round(sum(r.completeness for r in results) / n, 4),
        "avg_relevance": round(sum(r.relevance for r in results) / n, 4),
        "avg_groundedness": round(sum(r.groundedness for r in results) / n, 4),
        "avg_overall": round(sum(r.overall for r in results) / n, 4),
        "judge_count": float(n),
    }
