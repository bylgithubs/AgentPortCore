from __future__ import annotations

from agenthexcore.engine.server.schemas.health_schemas import StandardError
from fastapi.responses import JSONResponse


def _err(code: str, message: str, detail: dict | None = None, status: int = 400, request_id: str | None = None):
    return JSONResponse(
        status_code=status,
        content=StandardError(code=code, message=message, detail=detail, request_id=request_id).model_dump(),
    )
