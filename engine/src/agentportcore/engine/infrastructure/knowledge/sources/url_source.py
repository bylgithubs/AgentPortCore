from __future__ import annotations

import asyncio
import ipaddress
import mimetypes
import os
import re
import socket
from urllib.parse import urljoin, urlparse

from agentportcore.engine.infrastructure.knowledge.sources.base import (
    KnowledgeSource,
    SourceFetchResult,
)
from loguru import logger

try:
    import httpx

    _HTTPX_AVAILABLE = True
except ImportError:
    _HTTPX_AVAILABLE = False


_MAX_DOWNLOAD_SIZE = 20 * 1024 * 1024
_ALLOWED_SCHEMES = ("http", "https")


_URL_WHITELIST_ENV = "AGENTHEXCORE_URL_WHITELIST"


def _get_whitelist() -> list[str]:
    from agentportcore.engine.config.settings import get_settings

    try:
        s = get_settings()
        wl = s.knowledge_url_whitelist
        if wl:
            return list(wl)
    except Exception:
        pass
    env_val = os.environ.get(_URL_WHITELIST_ENV, "")
    if not env_val:
        return []
    return [item.strip() for item in env_val.split(",") if item.strip()]


def _extract_ext_from_url(url: str, content_type: str = "") -> str:
    parsed = urlparse(url)
    path = parsed.path or ""
    if "." in path:
        ext = os.path.splitext(path)[1].lower()
        if ext and len(ext) <= 8:
            return ext
    if content_type:
        guessed = mimetypes.guess_extension(content_type.split(";")[0].strip())
        if guessed:
            return guessed
    return ".html"


def _extract_filename(url: str, content_type: str = "") -> str:
    parsed = urlparse(url)
    path = parsed.path.strip("/")
    if path and "." in os.path.basename(path):
        return os.path.basename(path)[:200]
    ext = _extract_ext_from_url(url, content_type)
    hostname = parsed.hostname or "url"
    slug = re.sub(r"[^a-zA-Z0-9_-]", "_", hostname)[:60]
    return f"{slug}{ext}"


class UrlKnowledgeSource(KnowledgeSource):
    kind = "url"

    async def validate(self, uri: str) -> tuple[bool, str]:
        if not uri:
            return False, "URL cannot be empty"
        try:
            parsed = urlparse(uri)
        except Exception as exc:
            return False, f"Invalid URL: {exc}"

        if parsed.scheme not in _ALLOWED_SCHEMES:
            return False, f"URL must use http or https, got {parsed.scheme}"
        if not parsed.hostname:
            return False, "URL missing hostname"

        whitelist = _get_whitelist()
        if whitelist:
            hostname = parsed.hostname
            for allowed in whitelist:
                if allowed.startswith("*."):
                    domain = allowed[2:]
                    if hostname == domain or hostname.endswith(f".{domain}"):
                        return True, ""
                else:
                    if hostname == allowed or hostname.endswith(f".{allowed}"):
                        return True, ""
            return False, f"Domain '{hostname}' is not in URL whitelist"
        return True, ""

    async def _is_private_ip(self, hostname: str) -> bool:
        try:
            ip_list = await asyncio.to_thread(socket.getaddrinfo, hostname, None)
            for item in ip_list:
                ip_addr = item[4][0]
                ip_obj = ipaddress.ip_address(ip_addr)
                if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local:
                    return True
        except Exception as exc:
            logger.debug(f"DNS resolve failed for {hostname}: {exc}")
        return False

    async def fetch(self, uri: str, **kwargs) -> SourceFetchResult:
        if not _HTTPX_AVAILABLE:
            return SourceFetchResult(error="httpx is not installed (pip install httpx)", status="failed")

        is_valid, err = await self.validate(uri)
        if not is_valid:
            return SourceFetchResult(error=err, status="failed")

        parsed = urlparse(uri)
        if await self._is_private_ip(parsed.hostname):
            return SourceFetchResult(error="Access to private/internal IP addresses is forbidden", status="blocked")

        max_size = kwargs.get("max_size", _MAX_DOWNLOAD_SIZE)
        follow_redirects = kwargs.get("follow_redirects", True)
        max_redirects = kwargs.get("max_redirects", 5)
        timeout = kwargs.get("timeout", 30.0)
        headers = kwargs.get("headers") or {
            "User-Agent": (
                "AgentPortCore-RAG/1.0 (+https://agentportcore.local)"
            )
        }

        current_url = uri
        redirect_count = 0

        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                while True:
                    logger.debug(f"UrlKnowledgeSource fetching: {current_url}")

                    async with client.stream("GET", current_url, headers=headers) as response:
                        if response.status_code in (301, 302, 303, 307, 308) and follow_redirects:
                            if redirect_count >= max_redirects:
                                return SourceFetchResult(error="Too many redirects", status="failed")
                            redirect_count += 1
                            location = response.headers.get("Location")
                            if not location:
                                return SourceFetchResult(error="Redirect missing Location header", status="failed")
                            current_url = urljoin(current_url, location)

                            nparsed = urlparse(current_url)
                            if nparsed.scheme not in _ALLOWED_SCHEMES:
                                return SourceFetchResult(
                                    error=f"Redirect to disallowed scheme: {nparsed.scheme}",
                                    status="blocked",
                                )
                            if nparsed.hostname and await self._is_private_ip(nparsed.hostname):
                                return SourceFetchResult(
                                    error="Redirect to private/internal IP blocked",
                                    status="blocked",
                                )
                            continue

                        if response.status_code >= 400:
                            body = ""
                            async for chunk in response.aiter_bytes(chunk_size=4096):
                                body += chunk.decode("utf-8", errors="ignore")
                                if len(body) > 2000:
                                    break
                            return SourceFetchResult(
                                error=f"HTTP {response.status_code}: {body[:500]}",
                                status="failed",
                            )

                        content_type = response.headers.get("content-type", "application/octet-stream").split(";")[0].strip()

                        total_size = int(response.headers.get("content-length", 0) or 0)
                        if total_size > max_size:
                            return SourceFetchResult(
                                error=f"Content-Length {total_size} exceeds max {max_size}",
                                status="failed",
                            )

                        body = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=65536):
                            body.extend(chunk)
                            if len(body) > max_size:
                                return SourceFetchResult(
                                    error=f"Response body exceeds max_size {max_size}",
                                    status="failed",
                                )

                        final_url = str(response.url) if response.url else current_url
                        filename = _extract_filename(final_url, content_type)
                        ext = _extract_ext_from_url(final_url, content_type)

                        text = ""
                        if content_type.startswith("text/") or content_type in (
                            "application/json",
                            "application/xml",
                            "application/xhtml+xml",
                        ):
                            try:
                                text = body.decode("utf-8", errors="ignore")
                            except Exception:
                                text = ""

                        return SourceFetchResult(
                            content=bytes(body),
                            text=text,
                            source_url=final_url,
                            content_type=content_type,
                            file_name=filename,
                            file_ext=ext,
                            metadata={
                                "source_kind": "url",
                                "http_status": response.status_code,
                                "fetched_at": __import__("time").time(),
                                "redirect_count": redirect_count,
                            },
                            status="ok",
                        )

        except httpx.TimeoutException:
            return SourceFetchResult(error=f"Request timed out after {timeout}s", status="failed")
        except httpx.ConnectError as exc:
            return SourceFetchResult(error=f"Connection failed: {exc}", status="failed")
        except Exception as exc:
            logger.error(f"UrlKnowledgeSource unexpected error: {exc}")
            return SourceFetchResult(error=str(exc)[:500], status="failed")
