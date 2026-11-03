from __future__ import annotations

from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import BaseMessage, HumanMessage
from loguru import logger


class DocumentPreprocessMiddleware(AgentMiddleware):
    async def abefore_model(self, state: dict[str, Any], runtime=None) -> dict[str, Any] | None:
        messages = state.get("messages") or []
        if not messages:
            return None

        from agentportcore.engine.infrastructure.document.extractor import DocumentTextExtractor

        extractor = DocumentTextExtractor()
        modified = False
        new_messages: list[BaseMessage] = []

        for msg in messages:
            if not isinstance(msg, HumanMessage):
                new_messages.append(msg)
                continue

            content = msg.content
            if not isinstance(content, list):
                new_messages.append(msg)
                continue

            rebuilt_blocks: list[dict[str, Any]] = []
            for block in content:
                if not isinstance(block, dict):
                    rebuilt_blocks.append(block)
                    continue

                btype = block.get("type", "")
                if btype not in ("file", "document"):
                    rebuilt_blocks.append(block)
                    continue

                inner = block.get("file") or {}
                url = inner.get("file_url") if isinstance(inner, dict) else None
                if not url:
                    url = block.get("url", "")

                if not url:
                    rebuilt_blocks.append(block)
                    continue

                mime = inner.get("mime_type") if isinstance(inner, dict) else None
                fname = inner.get("file_name") if isinstance(inner, dict) else None
                if not fname:
                    meta = block.get("metadata") if isinstance(block.get("metadata"), dict) else None
                    if meta:
                        fname = meta.get("filename") or meta.get("file_name")

                try:
                    text = await extractor.extract(url, mime_type=mime, filename=fname)
                    label = fname or url.rsplit("/", 1)[-1].split("?")[0] or "document"
                    rebuilt_blocks.append({
                        "type": "text",
                        "text": f"[文档附件: {label}]\n{text}",
                    })
                    modified = True
                    logger.info(f"document_preprocess: extracted {len(text)} chars from {url[:80]}")
                except Exception as exc:
                    logger.warning(f"document_preprocess: failed to extract {url[:80]}: {exc}")
                    rebuilt_blocks.append({
                        "type": "text",
                        "text": f"[文档附件解析失败: {fname or url[:60]} — {exc}]",
                    })
                    modified = True

            if modified:
                new_msg = msg.model_copy() if hasattr(msg, "model_copy") else msg
                new_msg.content = rebuilt_blocks
                new_messages.append(new_msg)
            else:
                new_messages.append(msg)

        if modified:
            return {"messages": new_messages}
        return None


async def document_preprocess_hook(state: dict[str, Any]) -> dict[str, Any]:
    messages = state.get("messages") or []
    if not messages:
        return {"llm_input_messages": messages}

    mw = DocumentPreprocessMiddleware()
    result = await mw.abefore_model({"messages": messages}, None)
    if result and "messages" in result:
        return {"llm_input_messages": result["messages"]}
    return {"llm_input_messages": messages}