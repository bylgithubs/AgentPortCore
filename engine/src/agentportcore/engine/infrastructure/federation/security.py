from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass

from agentportcore.engine.config.settings import get_settings
from loguru import logger


@dataclass
class FederationSecurityConfig:
    signature_secret: str = ""
    clock_skew_seconds: int = 300
    max_request_body_bytes: int = 10 * 1024 * 1024
    require_signature: bool = False


def _load_config() -> FederationSecurityConfig:
    s = get_settings()
    return FederationSecurityConfig(
        signature_secret=getattr(s, "FEDERATION_SECRET", "") or "",
        require_signature=getattr(s, "FEDERATION_REQUIRE_SIGNATURE", False),
        clock_skew_seconds=int(getattr(s, "FEDERATION_CLOCK_SKEW", 300)),
    )


def sign_request(method: str, url: str, body: bytes, timestamp: int) -> str:
    cfg = _load_config()
    if not cfg.signature_secret:
        return ""
    payload = f"{method.upper()}\n{url}\n{timestamp}\n"
    payload_hash = hashlib.sha256(body or b"").hexdigest()
    payload += payload_hash
    return hmac.new(
        cfg.signature_secret.encode(),
        payload.encode(),
        hashlib.sha256,
    ).hexdigest()


def verify_signature(
    signature: str | None,
    method: str,
    url: str,
    body: bytes,
    timestamp: int | None,
    peer_id: str,
) -> tuple[bool, str | None]:
    cfg = _load_config()
    if not cfg.require_signature:
        return True, None
    if not signature:
        return False, "missing signature header"
    if not timestamp:
        return False, "missing timestamp header"
    now = int(time.time())
    if abs(now - timestamp) > cfg.clock_skew_seconds:
        return False, f"timestamp expired (skew={abs(now - timestamp)}s)"

    expected = sign_request(method, url, body, timestamp)
    if not hmac.compare_digest(expected, signature):
        logger.warning(f"federation signature mismatch from peer={peer_id}")
        return False, "signature verification failed"
    return True, None


def build_auth_headers(peer_id: str) -> dict[str, str]:
    cfg = _load_config()
    headers = {"X-AgentPortCore-Peer": peer_id}
    if cfg.signature_secret:
        ts = int(time.time())
        headers["X-AgentPortCore-Timestamp"] = str(ts)
        headers["X-AgentPortCore-Signature"] = sign_request("POST", "/a2a/invoke", b"{}", ts)
    return headers
