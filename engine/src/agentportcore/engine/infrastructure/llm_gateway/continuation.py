from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from loguru import logger

_TERMINAL_PUNCT = (
    ".", "。", "!", "！", "?", "？",
    "”", "「", "」", "【", "】", ")", "）",
    '"', "'", "`", ">", "|", "]", "}", "\n",
)


async def continue_if_length_truncated(
    partial_text: str,
    *,
    finish_reason: str | None = None,
    model: Any = None,
    max_rounds: int = 2,
    emit: Callable[[str], Awaitable[None]] | None = None,
) -> str:
    """当且仅当 finish_reason == "length" 时，自动续写被截断的文本并返回完整结果.

    - 仅在显式 length 截断时触发，避免对正常完整回答误续写.
    - emit: 可选异步回调，把续写增量推送到前端 (loading 事件), 实现续写也有打字效果.
    """
    if finish_reason != "length" or not partial_text:
        return partial_text

    llm = model
    if llm is None:
        try:
            from agentportcore.engine.infrastructure.llm_gateway.model_factory import create_llm

            llm = create_llm(max_tokens=4096)
        except Exception as exc:
            logger.warning(f"[continuation] create_llm failed, skip: {exc}")
            return partial_text

    full = partial_text
    for round_i in range(max_rounds):
        prompt = (
            "下面是一段因输出长度限制被截断的文本。请直接接续其末尾继续撰写，"
            "严格不要重复前面已有的任何内容，不要添加前缀说明或解释，"
            "保持原有的格式、语气与结构，直到完整自然收尾：\n\n"
            f"{full[-1800:]}"
        )
        delta = ""
        round_finish: str | None = None
        try:
            from langchain_core.messages import HumanMessage

            async for chunk in llm.astream([HumanMessage(content=prompt)]):
                text = getattr(chunk, "content", None) or ""
                if isinstance(text, list):
                    text = "".join(
                        b.get("text", "") for b in text if isinstance(b, dict)
                    )
                if text:
                    delta += text
                    if emit is not None:
                        try:
                            await emit(text)
                        except Exception:
                            pass
                meta = getattr(chunk, "response_metadata", None) or {}
                fr = meta.get("finish_reason")
                if fr:
                    round_finish = fr
        except Exception as exc:
            logger.warning(f"[continuation] round {round_i} stream failed: {exc}")
            break

        if not delta.strip():
            break
        full += delta
        # 本轮自然结束 (stop) 或已收尾，停止续写
        if round_finish != "length" or delta.rstrip().endswith(_TERMINAL_PUNCT):
            break

    logger.info(
        f"[continuation] length-truncated answer continued, "
        f"original_len={len(partial_text)} final_len={len(full)}"
    )
    return full
