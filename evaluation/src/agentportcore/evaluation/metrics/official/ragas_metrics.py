"""Ragas 官方 RAG 指标封装（惰性导入）。

Phase 0 探针已确认 ragas 0.4.4 在新路径 ``ragas.metrics.collections`` 下提供
``Faithfulness`` / ``ContextPrecision`` / ``ContextRecall`` / ``AnswerRelevancy``；
旧路径 ``ragas.metrics`` 已标记弃用，故统一走 collections 避免上游移除后断裂。

注意：ragas 0.4.x 指标构造必须显式注入 ``llm``（``AnswerRelevancy`` 还需
``embeddings``），评测内核不臆造模型配置，由上层 harness 传入；未提供
``embeddings`` 时自动省略 ``AnswerRelevancy``（返回其余 3 个指标）。
"""

from __future__ import annotations

from typing import Any


def make_ragas(llm: Any, embeddings: Any | None = None, **_: Any):
    from ragas.metrics.collections import (
        AnswerRelevancy,
        ContextPrecision,
        ContextRecall,
        Faithfulness,
    )

    metrics = [
        Faithfulness(llm=llm),
        ContextPrecision(llm=llm),
        ContextRecall(llm=llm),
    ]
    if embeddings is not None:
        metrics.append(AnswerRelevancy(llm=llm, embeddings=embeddings))
    return metrics


__all__ = ["make_ragas"]