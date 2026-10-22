from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest


pytestmark = pytest.mark.asyncio


@pytest.fixture
def provider():
    from agentportcore.engine.infrastructure.multimodal.provider import DefaultMultimodalProvider

    return DefaultMultimodalProvider(
        ocr_endpoint="http://ocr.example.com/ocr",
        asr_endpoint="http://asr.example.com/transcribe",
    )


def _make_httpx_mock(status_code: int, json_return=None, aenter_side_effect=None):
    mock_resp = MagicMock()
    mock_resp.status_code = status_code
    mock_resp.json.return_value = json_return or {}

    mock_client = MagicMock()
    if aenter_side_effect is not None:
        mock_client.__aenter__ = AsyncMock(side_effect=aenter_side_effect)
    else:
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(return_value=mock_resp)
    return mock_client


class TestOcrFallback:
    async def test_ocr_endpoint_exception_falls_back_to_rapidocr(self, provider):
        with patch.object(
            provider, "_download", new_callable=AsyncMock, return_value=b"fake-image-bytes"
        ), patch(
            "httpx.AsyncClient", return_value=_make_httpx_mock(
                200, aenter_side_effect=ConnectionRefusedError("ocr endpoint down")
            )
        ) as mock_client_class, patch.object(
            provider, "_rapidocr_bytes", return_value="hello ocr text"
        ) as mock_rapidocr:
            result = await provider.ocr("minio://bucket/photo.png")

        assert result == "hello ocr text"
        mock_rapidocr.assert_called_once()
        mock_client_class.assert_called()

    async def test_ocr_endpoint_non200_falls_back_to_rapidocr(self, provider):
        with patch.object(
            provider, "_download", new_callable=AsyncMock, return_value=b"fake"
        ), patch(
            "httpx.AsyncClient", return_value=_make_httpx_mock(500)
        ), patch.object(
            provider, "_rapidocr_bytes", return_value="fallback text"
        ) as mock_rapidocr:
            result = await provider.ocr("https://x.com/a.png")

        assert result == "fallback text"
        mock_rapidocr.assert_called_once()

    async def test_ocr_endpoint_success_takes_priority(self, provider):
        with patch.object(
            provider, "_download", new_callable=AsyncMock, return_value=b"fake"
        ), patch(
            "httpx.AsyncClient", return_value=_make_httpx_mock(200, {"text": "from mineru"})
        ), patch.object(
            provider, "_rapidocr_bytes", return_value="should not be called"
        ) as mock_rapidocr:
            result = await provider.ocr("https://x.com/a.png")

        assert result == "from mineru"
        mock_rapidocr.assert_not_called()

    async def test_ocr_no_endpoint_uses_rapidocr(self, provider):
        provider._ocr_endpoint = None
        with patch.object(
            provider, "_download", new_callable=AsyncMock, return_value=b"fake"
        ), patch.object(
            provider, "_rapidocr_bytes", return_value="rapidocr only"
        ) as mock_rapidocr:
            result = await provider.ocr("https://x.com/a.png")

        assert result == "rapidocr only"
        mock_rapidocr.assert_called_once()

    async def test_ocr_endpoint_success_empty_rapidocr_fallback(self, provider):
        with patch.object(
            provider, "_download", new_callable=AsyncMock, return_value=b"fake"
        ), patch(
            "httpx.AsyncClient", return_value=_make_httpx_mock(200, {"text": ""})
        ), patch.object(
            provider, "_rapidocr_bytes", return_value="rapidocr here"
        ) as mock_rapidocr:
            result = await provider.ocr("https://x.com/a.png")

        assert result == "rapidocr here"
        mock_rapidocr.assert_called_once()


class TestTranscribeFallback:
    async def test_transcribe_endpoint_exception_falls_back_to_faster_whisper(self, provider):
        with patch.object(
            provider, "_download", new_callable=AsyncMock, return_value=b"fake-audio"
        ), patch(
            "httpx.AsyncClient", return_value=_make_httpx_mock(
                200, aenter_side_effect=TimeoutError("funasr timeout")
            )
        ) as mock_client_class, patch.object(
            provider, "_faster_whisper_bytes", return_value="whisper transcript"
        ) as mock_fw:
            result = await provider.transcribe("https://x.com/audio.wav")

        assert result == "whisper transcript"
        mock_fw.assert_called_once()
        mock_client_class.assert_called()

    async def test_transcribe_endpoint_non200_falls_back_to_faster_whisper(self, provider):
        with patch.object(
            provider, "_download", new_callable=AsyncMock, return_value=b"fake"
        ), patch(
            "httpx.AsyncClient", return_value=_make_httpx_mock(404)
        ), patch.object(
            provider, "_faster_whisper_bytes", return_value="whisper fallback"
        ) as mock_fw:
            result = await provider.transcribe("https://x.com/a.mp3")

        assert result == "whisper fallback"
        mock_fw.assert_called_once()

    async def test_transcribe_endpoint_success_takes_priority(self, provider):
        with patch.object(
            provider, "_download", new_callable=AsyncMock, return_value=b"fake"
        ), patch(
            "httpx.AsyncClient", return_value=_make_httpx_mock(200, {"text": "from funasr"})
        ), patch.object(
            provider, "_faster_whisper_bytes", return_value="should not be called"
        ) as mock_fw:
            result = await provider.transcribe("https://x.com/a.mp3")

        assert result == "from funasr"
        mock_fw.assert_not_called()

    async def test_transcribe_no_endpoint_uses_faster_whisper(self, provider):
        provider._asr_endpoint = None
        with patch.object(
            provider, "_download", new_callable=AsyncMock, return_value=b"fake"
        ), patch.object(
            provider, "_faster_whisper_bytes", return_value="fw only"
        ) as mock_fw:
            result = await provider.transcribe("https://x.com/a.mp3")

        assert result == "fw only"
        mock_fw.assert_called_once()


class TestMetricsTimedDecorator:
    async def test_ocr_success_emits_metrics(self, provider):
        recorded: dict[str, list[tuple[float, dict]]] = {}

        class FakeMetrics:
            def observe(self, name: str, value: float, labels=None):
                recorded.setdefault(name, []).append((value, labels or {}))

            def incr(self, name: str, labels=None):
                recorded.setdefault(name, []).append((1, labels or {}))

        with patch("agentportcore.engine.infrastructure.multimodal.provider._metrics", FakeMetrics()):
            with patch.object(
                provider, "_download", new_callable=AsyncMock, return_value=b"fake"
            ), patch.object(
                provider, "_ocr_endpoint", None
            ), patch.object(
                provider, "_rapidocr_bytes", return_value="ok"
            ):
                result = await provider.ocr("https://x.com/a.png")

        durations = recorded.get("multimodal_ocr_duration_ms", [])
        totals = recorded.get("multimodal_ocr_total", [])
        assert len(durations) >= 1
        assert len(totals) >= 1
        assert durations[0][0] >= 0
        assert totals[0][1].get("error") == "false"
        assert result == "ok"

    async def test_transcribe_download_failure_emits_false_error(self, provider):
        recorded: dict[str, list[tuple[float, dict]]] = {}

        class FakeMetrics:
            def observe(self, name: str, value: float, labels=None):
                recorded.setdefault(name, []).append((value, labels or {}))

            def incr(self, name: str, labels=None):
                recorded.setdefault(name, []).append((1, labels or {}))

        with patch("agentportcore.engine.infrastructure.multimodal.provider._metrics", FakeMetrics()):
            with patch.object(
                provider, "_download", new_callable=AsyncMock, side_effect=RuntimeError("boom")
            ):
                result = await provider.transcribe("https://x.com/a.mp3")

        durations = recorded.get("multimodal_transcribe_duration_ms", [])
        totals = recorded.get("multimodal_transcribe_total", [])
        assert len(durations) >= 1
        assert len(totals) >= 1
        assert totals[0][1].get("error") == "false"
        assert "[transcribe failed" in result