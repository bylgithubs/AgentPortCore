from __future__ import annotations

import asyncio
import base64
import functools
import inspect
import io
import os
import time
import uuid as _uuid
from typing import Any

import httpx
from agentportcore.engine.infrastructure.observability import metrics as _metrics
from agentportcore.engine.infrastructure.observability.otel_tracer import traced
from loguru import logger


def _timed(name: str):
    """简易 metrics 装饰器：记录 duration_ms + total，labels 带 error=true/false。"""

    def _decorator(func):
        is_async = inspect.iscoroutinefunction(func)
        metric_duration = f"multimodal_{name}_duration_ms"
        metric_total = f"multimodal_{name}_total"

        if is_async:

            @functools.wraps(func)
            async def _async_wrapper(*args, **kwargs):
                start = time.perf_counter()
                error_label = "false"
                try:
                    return await func(*args, **kwargs)
                except Exception:
                    error_label = "true"
                    raise
                finally:
                    duration_ms = (time.perf_counter() - start) * 1000
                    try:
                        _metrics.observe(metric_duration, duration_ms, labels={"error": error_label})
                        _metrics.incr(metric_total, labels={"error": error_label})
                    except Exception:
                        pass

            return _async_wrapper

        @functools.wraps(func)
        def _sync_wrapper(*args, **kwargs):
            start = time.perf_counter()
            error_label = "false"
            try:
                return func(*args, **kwargs)
            except Exception:
                error_label = "true"
                raise
            finally:
                duration_ms = (time.perf_counter() - start) * 1000
                try:
                    _metrics.observe(metric_duration, duration_ms, labels={"error": error_label})
                    _metrics.incr(metric_total, labels={"error": error_label})
                except Exception:
                    pass

        return _sync_wrapper

    return _decorator


class _EndpointCircuitWrapper:
    def __init__(self, name: str, *, failure_threshold: int = 3, recovery_timeout: float = 20.0) -> None:
        self.name = name
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self._state = "CLOSED"
        self._failure_count = 0
        self._last_failure = 0.0
        self._half_open_calls = 0
        self._half_open_success = 0
        self._lock = asyncio.Lock()

    @property
    def state(self) -> str:
        if self._state == "OPEN":
            if time.monotonic() - self._last_failure > self._recovery_timeout:
                self._state = "HALF_OPEN"
                self._half_open_calls = 0
                self._half_open_success = 0
        return self._state

    async def call(self, coro):
        st = self.state
        if st == "OPEN":
            raise RuntimeError(f"endpoint circuit {self.name} is OPEN")
        if st == "HALF_OPEN":
            async with self._lock:
                if self._half_open_calls >= 2:
                    raise RuntimeError(f"endpoint circuit {self.name} HALF_OPEN exhausted")
                self._half_open_calls += 1
        try:
            result = await coro()
        except Exception:
            async with self._lock:
                self._failure_count += 1
                self._last_failure = time.monotonic()
                if self._state == "HALF_OPEN":
                    self._state = "OPEN"
                    self._half_open_success = 0
                elif self._failure_count >= self._failure_threshold:
                    self._state = "OPEN"
                    logger.warning(f"endpoint circuit {self.name} OPEN after {self._failure_count} failures")
            raise
        async with self._lock:
            if self._state == "HALF_OPEN":
                self._half_open_success += 1
                if self._half_open_success >= 2:
                    self._state = "CLOSED"
                    self._failure_count = 0
                    logger.info(f"endpoint circuit {self.name} CLOSED (recovered)")
            else:
                self._failure_count = max(0, self._failure_count - 1)
        return result


class DefaultMultimodalProvider:
    """多模态能力提供者：OCR / 视觉分析 / 表格提取 / 图像生成 / 语音转写。

    外部 endpoint 失败时自动回退到本地实现（RapidOCR / PaddleOCR / faster-whisper 等）。
    每个外部 endpoint 都通过 _EndpointCircuitWrapper 做熔断保护。
    """

    def __init__(
        self,
        *,
        ocr_endpoint: str | None = None,
        paddlex_endpoint: str | None = None,
        asr_endpoint: str | None = None,
        vision_endpoint: str | None = None,
        image_gen_endpoint: str | None = None,
    ) -> None:
        self._ocr_endpoint = ocr_endpoint or os.environ.get("MINERU_OCR_ENDPOINT")
        self._paddlex_endpoint = paddlex_endpoint or os.environ.get("PADDLEX_API_URL")
        self._asr_endpoint = asr_endpoint or os.environ.get("FUNASR_API_URL") or os.environ.get("ASR_ENDPOINT")
        self._vision_endpoint = vision_endpoint or os.environ.get("VISION_ANALYZE_ENDPOINT")
        self._image_gen_endpoint = image_gen_endpoint or os.environ.get("IMAGE_GEN_ENDPOINT")

        self._circuits: dict[str, _EndpointCircuitWrapper] = {
            "ocr": _EndpointCircuitWrapper("ocr_endpoint"),
            "paddlex": _EndpointCircuitWrapper("paddlex_endpoint"),
            "asr": _EndpointCircuitWrapper("asr_endpoint"),
            "vision": _EndpointCircuitWrapper("vision_endpoint"),
            "image_gen": _EndpointCircuitWrapper("image_gen_endpoint"),
        }

    def _circuit_for(self, name: str) -> _EndpointCircuitWrapper:
        return self._circuits[name]

    def circuit_states(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for name, c in self._circuits.items():
            out[name] = {
                "state": c.state,
                "failure_count": c._failure_count,
                "last_failure_ts": c._last_failure or None,
                "recovery_timeout": c._recovery_timeout,
            }
        return out

    # ── URL 辅助 ────────────────────────────────────────────────────────────────

    @staticmethod
    def _resolve_url(url: str) -> str:
        if url.startswith("minio://"):
            bucket_key = url[len("minio://"):]
            return f"http://localhost:9000/{bucket_key}"
        return url

    @staticmethod
    def _guess_mime_from_url(url: str) -> str:
        ext = url.rsplit(".", 1)[-1].lower().split("?")[0] if "." in url else ""
        _EXT_MIME = {
            "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
            "webp": "image/webp", "gif": "image/gif", "bmp": "image/bmp",
            "tiff": "image/tiff", "tif": "image/tiff",
            "pdf": "application/pdf",
            "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg",
            "mp4": "video/mp4", "mov": "video/quicktime",
        }
        return _EXT_MIME.get(ext, "application/octet-stream")

    async def _download(self, url: str) -> bytes:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                return resp.content
        except Exception as exc:
            logger.warning(f"multimodal download failed for {url}: {exc}; trying store fallback")
            data = await self._fetch_from_store(url)
            if data is not None:
                return data
            raise

    async def _fetch_from_store(self, url: str) -> bytes | None:
        """本系统 minio 生成的 url 不含 tenant/{tid}/ 前缀, HTTP 直连会 404。
        此处回退到 object store 取字节 (含后缀扫描兜底), 覆盖 OCR/vision/table/asr。"""
        try:
            from agentportcore.engine.infrastructure.document.extractor import (
                DocumentTextExtractor,
                _url_to_key,
            )
            from agentportcore.engine.infrastructure.multimodal.storage import get_multimodal_store

            store = get_multimodal_store()
            key = _url_to_key(url)
            if not key:
                return None
            data = await store.get(key)
            if data is not None:
                return data
            return await DocumentTextExtractor._fallback_get_by_suffix(store, key)
        except Exception:
            return None

    # ── OCR ──────────────────────────────────────────────────────────────────────

    @_timed("ocr")
    @traced("multimodal.ocr", attr_keys=("image_url",))
    async def ocr(self, image_url: str) -> str:
        import base64

        try:
            url = self._resolve_url(image_url)
            data = await self._download(url)
        except Exception as exc:
            logger.warning(f"multimodal.ocr download failed: {exc}")
            return ""

        b64 = base64.b64encode(data).decode("utf-8")
        mime = self._guess_mime_from_url(url)

        if self._ocr_endpoint:
            try:
                cb = self._circuit_for("ocr")
                async def _call_ocr():
                    async with httpx.AsyncClient(timeout=60) as client:
                        resp = await client.post(
                            f"{self._ocr_endpoint.rstrip('/')}/ocr",
                            json={"file_data": b64, "mime_type": mime},
                        )
                        if resp.status_code != 200:
                            raise RuntimeError(f"ocr endpoint HTTP {resp.status_code}")
                        payload = resp.json()
                        text = payload.get("text") or (payload.get("result") or {}).get("text") or ""
                        text = str(text).strip()
                        if not text:
                            raise RuntimeError("ocr endpoint returned empty text")
                        return text

                return await cb.call(_call_ocr)
            except Exception as exc:
                logger.debug(f"multimodal.ocr endpoint ({self._ocr_endpoint}) failed: {exc}; falling back")

        if self._paddlex_endpoint:
            try:
                cb = self._circuit_for("paddlex")
                async def _call_paddlex():
                    async with httpx.AsyncClient(timeout=60) as client:
                        resp = await client.post(
                            self._paddlex_endpoint.rstrip("/") + "/predict",
                            json={"file_data": b64},
                        )
                        if resp.status_code != 200:
                            raise RuntimeError(f"paddlex HTTP {resp.status_code}")
                        payload = resp.json()
                        result = payload.get("text") or str(payload.get("result", ""))
                        result = str(result).strip()
                        if not result:
                            raise RuntimeError("paddlex returned empty text")
                        return result

                return await cb.call(_call_paddlex)
            except Exception as exc:
                logger.debug(f"multimodal.ocr paddlex failed: {exc}; falling back")

        return self._rapidocr_bytes(data)

    def _rapidocr_bytes(self, data: bytes) -> str:
        try:
            from rapidocr_onnxruntime import RapidOCR

            engine = getattr(self, "_rapidocr_engine", None) or RapidOCR()
            self._rapidocr_engine = engine
            result, _ = engine(data)
            if not result:
                return ""
            return "\n".join(r[1] for r in result)
        except Exception as exc:
            logger.debug(f"rapidocr fallback failed: {exc}; trying pytesseract")
            try:
                import pytesseract
                from PIL import Image

                img = Image.open(io.BytesIO(data))
                return pytesseract.image_to_string(img)
            except Exception as exc2:
                logger.debug(f"pytesseract also failed: {exc2}")
                return ""

    # ── Vision Analyze ────────────────────────────────────────────────────────────

    @_timed("vision_analyze")
    @traced("multimodal.vision_analyze", attr_keys=("image_url", "prompt"))
    async def vision_analyze(self, image_url: str, prompt: str) -> str:
        try:
            url = self._resolve_url(image_url)
            data = await self._download(url)
        except Exception as exc:
            logger.warning(f"vision_analyze download failed: {exc}")
            return "[vision_analyze failed]"

        if self._vision_endpoint:
            try:
                b64 = base64.b64encode(data).decode("utf-8")
                cb = self._circuit_for("vision")
                async def _call_vision():
                    async with httpx.AsyncClient(timeout=60) as client:
                        resp = await client.post(
                            self._vision_endpoint,
                            json={"image": b64, "prompt": prompt},
                        )
                        if resp.status_code != 200:
                            raise RuntimeError(f"vision endpoint HTTP {resp.status_code}")
                        payload = resp.json()
                        text = str(payload.get("text") or payload.get("result") or "").strip()
                        if not text:
                            raise RuntimeError("vision endpoint returned empty text")
                        return text

                return await cb.call(_call_vision)
            except Exception as exc:
                logger.debug(f"vision endpoint failed: {exc}; returning description stub")

        return f"[vision_analyze fallback: image={image_url}, prompt={prompt[:60]}...]"

    # ── Table Extract ────────────────────────────────────────────────────────────

    @_timed("table_extract")
    @traced("multimodal.table_extract", attr_keys=("image_url",))
    async def table_extract(self, image_url: str) -> str:
        try:
            url = self._resolve_url(image_url)
            data = await self._download(url)
        except Exception as exc:
            logger.warning(f"table_extract download failed: {exc}")
            return ""

        if self._paddlex_endpoint:
            try:
                b64 = base64.b64encode(data).decode("utf-8")
                cb = self._circuit_for("paddlex")
                async def _call_table():
                    async with httpx.AsyncClient(timeout=60) as client:
                        resp = await client.post(
                            self._paddlex_endpoint.rstrip("/") + "/table",
                            json={"file_data": b64},
                        )
                        if resp.status_code != 200:
                            raise RuntimeError(f"paddlex table HTTP {resp.status_code}")
                        payload = resp.json()
                        tables = payload.get("tables") or payload.get("result") or []
                        if not (isinstance(tables, list) and tables):
                            raise RuntimeError("paddlex table returned empty")
                        rows = []
                        for t in tables:
                            if isinstance(t, dict):
                                rows.append(t.get("markdown") or str(t.get("data", "")))
                            else:
                                rows.append(str(t))
                        return "\n".join(rows)

                return await cb.call(_call_table)
            except Exception as exc:
                logger.debug(f"table paddlex failed: {exc}; falling back")

        return self._rapidocr_bytes(data)

    # ── Image Generation ─────────────────────────────────────────────────────────

    @_timed("generate_image")
    @traced("multimodal.generate_image", attr_keys=("prompt", "size"))
    async def generate_image(self, prompt: str, size: str = "1024x1024") -> str:
        if not self._image_gen_endpoint:
            logger.info("generate_image: no endpoint configured, returning stub URL")
            return f"stub://generated/{_uuid.uuid4().hex}.png"

        try:
            cb = self._circuit_for("image_gen")
            async def _call_gen():
                async with httpx.AsyncClient(timeout=120) as client:
                    resp = await client.post(
                        self._image_gen_endpoint,
                        json={"prompt": prompt, "size": size},
                    )
                    if resp.status_code != 200:
                        raise RuntimeError(f"image gen HTTP {resp.status_code}")
                    payload = resp.json()
                    url = payload.get("url") or payload.get("image_url")
                    if not url:
                        raise RuntimeError("image gen returned no URL")
                    return str(url)

            return await cb.call(_call_gen)
        except Exception as exc:
            logger.debug(f"image gen endpoint failed: {exc}; returning stub")

        return f"stub://generated/{_uuid.uuid4().hex}.png"

    # ── Speech Transcription ─────────────────────────────────────────────────────

    @_timed("transcribe")
    @traced("multimodal.transcribe", attr_keys=("audio_url",))
    async def transcribe(self, audio_url: str) -> str:
        try:
            url = self._resolve_url(audio_url)
            data = await self._download(url)
        except Exception as exc:
            logger.warning(f"[transcribe failed] download error: {exc}")
            return f"[transcribe failed] download error: {exc}"

        if self._asr_endpoint:
            try:
                b64 = base64.b64encode(data).decode("utf-8")
                cb = self._circuit_for("asr")
                async def _call_asr():
                    async with httpx.AsyncClient(timeout=120) as client:
                        resp = await client.post(
                            self._asr_endpoint,
                            json={"audio": b64, "format": self._guess_mime_from_url(url)},
                        )
                        if resp.status_code != 200:
                            raise RuntimeError(f"asr HTTP {resp.status_code}")
                        payload = resp.json()
                        text = payload.get("text") or str(payload.get("result", "")).strip()
                        if not text:
                            raise RuntimeError("asr returned empty text")
                        return text

                return await cb.call(_call_asr)
            except Exception as exc:
                logger.debug(f"multimodal.transcribe endpoint ({self._asr_endpoint}) failed: {exc}; falling back")

        return self._faster_whisper_bytes(data)

    def _faster_whisper_bytes(self, data: bytes) -> str:
        try:
            from faster_whisper import WhisperModel

            model = getattr(self, "_whisper_model", None) or WhisperModel("small", device="cpu", compute_type="int8")
            self._whisper_model = model
            segments, _info = model.transcribe(data, beam_size=1)
            return "".join(seg.text for seg in segments).strip()
        except Exception as exc:
            logger.debug(f"faster-whisper fallback failed: {exc}")
            return ""


_provider_instance: DefaultMultimodalProvider | None = None


def get_multimodal_provider() -> DefaultMultimodalProvider:
    global _provider_instance
    if _provider_instance is None:
        _provider_instance = DefaultMultimodalProvider()
    return _provider_instance
