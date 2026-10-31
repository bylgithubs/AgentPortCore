from __future__ import annotations

import asyncio
import json as _json
from collections.abc import AsyncIterator
from typing import Any

from agentportcore.engine.server.schemas.health_schemas import StandardError
from fastapi.responses import JSONResponse, StreamingResponse

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}

KEEPALIVE_TIMEOUT = 25.0


def _sse_frame(event_type: str, payload: Any, seq: int | None = None) -> str:
    wrapper: dict[str, Any] = {
        "event_type": event_type,
        "payload": payload,
    }
    if seq is not None:
        wrapper["seq"] = seq
    try:
        body = _json.dumps(wrapper, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        body = _json.dumps(wrapper, ensure_ascii=False)
    lines: list[str] = []
    if seq is not None:
        lines.append(f"id: {seq}")
    lines.append(f"event: {event_type}")
    lines.append(f"data: {body}")
    return "\n".join(lines) + "\n\n"


async def sse_stream(
    queue: asyncio.Queue,
    *,
    keepalive: float = KEEPALIVE_TIMEOUT,
    resume_from_seq: int | None = None,
    on_connect: str | None = None,
    on_connect_payload: Any = None,
) -> AsyncIterator[str]:
    """通用 SSE 帧生成器，自动处理 keepalive + seq 头 + resume 过滤。"""
    if on_connect is not None:
        yield _sse_frame(on_connect, on_connect_payload)
    while True:
        try:
            event = await asyncio.wait_for(queue.get(), timeout=keepalive)
        except TimeoutError:
            yield ": keepalive\n\n"
            continue
        if resume_from_seq is not None and event.seq <= resume_from_seq:
            continue
        yield _sse_frame(event.event_type, event.payload, getattr(event, "seq", None))


def make_sse_response(generator: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(generator, media_type="text/event-stream", headers=SSE_HEADERS)


def _err(code: str, message: str, detail: dict | None = None, status: int = 400, request_id: str | None = None):
    return JSONResponse(
        status_code=status,
        content=StandardError(code=code, message=message, detail=detail, request_id=request_id).model_dump(),
    )
