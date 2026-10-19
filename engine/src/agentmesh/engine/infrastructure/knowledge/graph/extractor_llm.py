from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger

from agentmesh.engine.config.settings import get_settings
from agentmesh.engine.domain.ports.graph_extractor import GraphExtractionResult, GraphExtractorPort

_SYSTEM_PROMPT = """You are an expert at extracting entities and relations from text.
Return ONLY a valid JSON object with this exact structure:
{
  "relations": [
    {
      "source": {"text": "entity name", "label": "entity type", "attributes": [{"text": "value", "label": "attribute"}]},
      "target": {"text": "entity name", "label": "entity type", "attributes": [{"text": "value", "label": "attribute"}]},
      "text": "relation description",
      "label": "relation type"
    }
  ]
}

Rules:
- Extract ALL meaningful entities (people, orgs, products, concepts, places, dates, etc.)
- Each relation connects exactly two entities
- Use short, descriptive labels in ALL CAPS for relation types (e.g., "WORKS_AT", "LOCATED_IN", "DEPENDS_ON")
- Return valid JSON only, no markdown, no explanation."""


class LlmGraphExtractor(GraphExtractorPort):
    def __init__(
        self,
        *,
        model: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 8192,
    ) -> None:
        s = get_settings()
        self._model = model or s.graph_extractor_model
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._gateway = None
        self._semaphore = asyncio.Semaphore(s.graph_extractor_max_concurrency)
        self._timeout_seconds = s.graph_extractor_timeout_seconds
        self._max_retry = s.graph_extractor_max_retry

    def _get_gateway(self):
        if self._gateway is None:
            from agentmesh.engine.infrastructure.llm_gateway.provider_gateway import LLMProviderGateway
            self._gateway = LLMProviderGateway()
        return self._gateway

    async def extract(self, text: str) -> GraphExtractionResult:
        gateway = self._get_gateway()
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": text[:32000]},
        ]

        last_exc: Exception | None = None
        for attempt in range(self._max_retry):
            try:
                async with self._semaphore:
                    response = await asyncio.wait_for(
                        gateway.chat(
                            messages,
                            model=self._model,
                            temperature=self._temperature,
                            max_tokens=self._max_tokens,
                        ),
                        timeout=self._timeout_seconds,
                    )
                raw = getattr(response, "content", str(response))
                return self._parse(raw)
            except asyncio.TimeoutError:
                logger.warning(
                    f"LlmGraphExtractor timeout (attempt {attempt + 1}/{self._max_retry})"
                )
                last_exc = TimeoutError("graph extractor LLM call timed out")
            except Exception as exc:
                logger.warning(
                    f"LlmGraphExtractor LLM call failed (attempt {attempt + 1}/{self._max_retry}): {exc}"
                )
                last_exc = exc

            if attempt < self._max_retry - 1:
                await asyncio.sleep(min(2 ** attempt, 10))

        logger.error(f"LlmGraphExtractor exhausted retries: {last_exc}")
        return GraphExtractionResult()

    @staticmethod
    def _parse(raw: str) -> GraphExtractionResult:
        try:
            import json

            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                try:
                    import json_repair

                    repaired = json_repair.repair_json(raw, return_objects=True)
                    data = repaired if isinstance(repaired, dict) else {}
                except Exception:
                    logger.warning("Graph extractor JSON parse failed after repair")
                    return GraphExtractionResult()

            raw_relations = data.get("relations", []) or []
            entities: list[dict[str, Any]] = []
            relations: list[dict[str, Any]] = []
            seen_names: set[str] = set()

            for rel in raw_relations:
                if not isinstance(rel, dict):
                    continue
                src = rel.get("source") or {}
                tgt = rel.get("target") or {}
                relations.append(
                    {
                        "source": src,
                        "target": tgt,
                        "text": rel.get("text", ""),
                        "label": rel.get("label", "RELATED_TO"),
                    }
                )
                for side in (src, tgt):
                    name = side.get("text")
                    if name and name not in seen_names:
                        seen_names.add(name)
                        entities.append(
                            {
                                "text": name,
                                "label": side.get("label", "UNKNOWN"),
                                "attributes": side.get("attributes", []),
                            }
                        )

            return GraphExtractionResult(
                entities=entities,
                relations=relations,
                metadata={"raw_count": len(raw_relations)},
            )
        except Exception as exc:
            logger.warning(f"Graph extractor parse error: {exc}")
            return GraphExtractionResult()