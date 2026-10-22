from __future__ import annotations

import time


async def echo_tool(message: str) -> dict:
    return {"echo": message, "ts": time.time()}


async def health_tool() -> dict:
    return {"status": "ok", "service": "agentportcore-mcp-ecosystem", "ts": time.time()}
