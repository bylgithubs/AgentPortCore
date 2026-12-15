"""Langfuse external code-eval executor HTTP 服务。

契约（来自 langfuse-worker:4.88 ``externalCodeEvalDispatcher``）：
  - POST ``/evaluate``
  - 请求体: ``{ apiVersion, scope, runtime:{language}, execution:{jobExecutionId}, code:{source}, payload }``
  - 鉴权: header ``x-langfuse-signature: t=<unix_ts>,v1=<hex(hmac-sha256(timestamp.body, secret))>``
  - 成功响应 200: ``{ scores: [{ name, value, dataType?, comment?, configId?, metadata? }] }``
  - 用户代码错误 422: ``{ error: { code, message } }``（worker 会把此错误回写到 job，不重试）
  - 其余非 2xx: worker 视为外部执行器故障（部分状态码重试）
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from .runtime import (
    ExecutorError,
    build_ctx,
    result_to_wire,
    run_user_code,
)

logging.basicConfig(
    level=os.environ.get("EXECUTOR_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("code-eval-executor")

SIGNING_SECRET = os.environ.get("EXECUTOR_SIGNING_SECRET", "")
TIMEOUT_S = int(os.environ.get("EXECUTOR_TIMEOUT_S", "12"))
MAX_SKEW_S = int(os.environ.get("EXECUTOR_SIGNATURE_MAX_SKEW_S", "300"))
SUPPORTED_LANGUAGES = {"PYTHON"}


def _verify_signature(body: bytes, header: str | None) -> bool:
    if not SIGNING_SECRET:
        return True  # 未配置 secret 时跳过校验（仅可信内网）
    if not header:
        return False
    parts: dict[str, str] = {}
    for token in header.split(","):
        key, sep, value = token.partition("=")
        if sep:
            parts[key.strip()] = value.strip()
    ts = parts.get("t")
    sig = parts.get("v1")
    if not ts or not sig:
        return False
    try:
        ts_i = int(ts)
    except ValueError:
        return False
    if abs(time.time() - ts_i) > MAX_SKEW_S:
        return False
    expected = hmac.new(
        SIGNING_SECRET.encode("utf-8"),
        f"{ts}.".encode("utf-8") + body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, sig)


class Handler(BaseHTTPRequestHandler):
    server_version = "agentportcore-code-eval-executor/1.0"

    def log_message(self, fmt: str, *args) -> None:  # noqa: A002
        log.info("%s - %s", self.address_string(), fmt % args)

    def _send_json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/health", "/healthz"):
            self._send_json(200, {"status": "ok"})
            return
        self._send_json(404, {"error": {"code": "NOT_FOUND", "message": self.path}})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/evaluate":
            self._send_json(404, {"error": {"code": "NOT_FOUND", "message": self.path}})
            return
        length = int(self.headers.get("Content-Length", 0) or 0)
        body = self.rfile.read(length) if length > 0 else b""
        if not _verify_signature(body, self.headers.get("x-langfuse-signature")):
            log.warning("signature verification failed")
            self._send_json(401, {"error": {"code": "UNAUTHORIZED", "message": "invalid signature"}})
            return
        try:
            req = json.loads(body.decode("utf-8"))
        except json.JSONDecodeError as e:
            self._send_json(400, {"error": {"code": "INVALID_REQUEST", "message": str(e)}})
            return

        runtime = req.get("runtime") or {}
        language = str(runtime.get("language", "")).upper()
        if language not in SUPPORTED_LANGUAGES:
            self._send_json(422, {
                "error": {
                    "code": "UNSUPPORTED_RUNTIME",
                    "message": f"only {sorted(SUPPORTED_LANGUAGES)} supported, got {language!r}",
                }
            })
            return

        code = req.get("code") or {}
        source = code.get("source")
        if not isinstance(source, str) or not source.strip():
            self._send_json(422, {"error": {"code": "INVALID_REQUEST", "message": "code.source is required"}})
            return

        scope = req.get("scope") or {}
        job_id = (req.get("execution") or {}).get("jobExecutionId")
        log.info(
            "evaluate org=%s project=%s evaluator=%s job=%s lang=%s bytes=%d",
            scope.get("organizationId"),
            scope.get("projectId"),
            scope.get("evaluatorId"),
            job_id,
            language,
            len(source),
        )

        try:
            ctx = build_ctx(req.get("payload") or {})
            result = run_user_code(source, ctx, TIMEOUT_S)
            wire = result_to_wire(result)
            log.info("result job=%s scores=%d", job_id, len(wire["scores"]))
            self._send_json(200, wire)
        except ExecutorError as e:
            log.warning("executor error job=%s code=%s msg=%s", job_id, e.code, e)
            self._send_json(422, {"error": {"code": e.code, "message": str(e)}})
        except Exception as e:  # noqa: BLE001
            log.exception("unexpected error job=%s", job_id)
            self._send_json(500, {"error": {"code": "INTERNAL_ERROR", "message": str(e)}})


def main() -> None:
    port = int(os.environ.get("EXECUTOR_PORT", "8080"))
    if not SIGNING_SECRET:
        log.warning("EXECUTOR_SIGNING_SECRET not set; signature verification disabled (trusted network only)")
    server = HTTPServer(("0.0.0.0", port), Handler)
    log.info("code-eval-executor listening on :%d (timeout=%ds, languages=%s)", port, TIMEOUT_S, sorted(SUPPORTED_LANGUAGES))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("shutting down")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()