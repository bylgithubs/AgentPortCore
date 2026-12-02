from __future__ import annotations

from typing import Any


def extract_llm_text(response: Any) -> str:
    """从 LLM 调用结果中安全提取文本内容。

    llm.chat() 可能返回：
    - str
    - LangChain AIMessage（有 .content 属性，可能是 str 或 list[dict]）
    - 其他带 .content 的对象
    """
    if response is None:
        return ""
    if isinstance(response, str):
        return response
    content = getattr(response, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if text:
                    parts.append(str(text))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    if content is not None:
        return str(content)
    return str(response)
