from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest




@pytest.fixture
def parser():
    from agentportcore.engine.infrastructure.knowledge.parsers.video_parser import VideoParser

    return VideoParser()


@pytest.fixture
def fake_mp4(tmp_path):
    p = tmp_path / "sample.mp4"
    p.write_bytes(b"fake mp4 bytes")
    return str(p)


def test_supported_extensions_cover_all_variants(parser):
    exts = parser.supported_extensions
    assert ".mp4" in exts
    assert ".mov" in exts
    assert ".avi" in exts
    assert ".mkv" in exts
    assert ".m4v" in exts
    assert ".webm" in exts
    assert ".flv" in exts
    assert ".wmv" in exts
    assert len(exts) == 8


@pytest.mark.asyncio
async def test_parse_file_not_found_returns_graceful_message(parser, tmp_path):
    result = await parser.parse(str(tmp_path / "nope.mp4"))
    assert "not found" in result
    assert "nope.mp4" in result


@patch("subprocess.run")
@pytest.mark.asyncio
async def test_ffmpeg_file_not_found_fallback_no_audio(mock_run, parser, fake_mp4):
    mock_run.side_effect = FileNotFoundError("ffmpeg not installed")
    text = await parser._extract_and_transcribe(Path(fake_mp4))
    assert text == ""


@patch("subprocess.run")
async def test_ffmpeg_nonzero_returncode_fallback(mock_run, parser, fake_mp4):
    mock_run.return_value = MagicMock(returncode=1, stderr="bad input")
    text = await parser._extract_and_transcribe(Path(fake_mp4))
    assert text == ""


@patch("subprocess.run")
async def test_ffmpeg_success_but_audio_missing_fallback(mock_run, parser, fake_mp4):
    mock_run.return_value = MagicMock(returncode=0, stderr="")
    text = await parser._extract_and_transcribe(Path(fake_mp4))
    assert text == ""


@patch(
    "agentportcore.engine.infrastructure.knowledge.parsers.video_parser."
    "VideoParser._extract_and_transcribe",
    new_callable=AsyncMock,
)
@patch(
    "agentportcore.engine.infrastructure.knowledge.parsers.video_parser."
    "VideoParser._sample_and_ocr_frames",
    new_callable=AsyncMock,
)
async def test_parse_combines_audio_and_frame_texts(
    mock_ocr, mock_transcribe, parser, fake_mp4
):
    mock_transcribe.return_value = "hello from transcript"
    mock_ocr.return_value = ["[frame@0.5s] title", "[frame@1.0s] subtitle"]
    result = await parser.parse(fake_mp4)
    assert "hello from transcript" in result
    assert "--- visual content ---" in result
    assert "[frame@0.5s] title" in result


@patch(
    "agentportcore.engine.infrastructure.knowledge.parsers.video_parser."
    "VideoParser._extract_and_transcribe",
    new_callable=AsyncMock,
)
@patch(
    "agentportcore.engine.infrastructure.knowledge.parsers.video_parser."
    "VideoParser._sample_and_ocr_frames",
    new_callable=AsyncMock,
)
async def test_parse_when_both_empty_returns_no_content_message(
    mock_ocr, mock_transcribe, parser, fake_mp4
):
    mock_transcribe.return_value = ""
    mock_ocr.return_value = []
    result = await parser.parse(fake_mp4)
    assert "no audio track" in result
    assert "OCR failed" in result


@patch(
    "agentportcore.engine.infrastructure.knowledge.parsers.video_parser."
    "VideoParser._extract_and_transcribe",
    new_callable=AsyncMock,
)
@patch(
    "agentportcore.engine.infrastructure.knowledge.parsers.video_parser."
    "VideoParser._sample_and_ocr_frames",
    new_callable=AsyncMock,
)
async def test_parse_audio_only_no_ocr(
    mock_ocr, mock_transcribe, parser, fake_mp4
):
    mock_transcribe.return_value = "pure transcript"
    mock_ocr.return_value = []
    result = await parser.parse(fake_mp4)
    assert "pure transcript" in result
    assert "--- visual content ---" not in result


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_sample_frames_returns_empty_when_cv2_unavailable(monkeypatch, parser, fake_mp4):
    import sys as _sys
    snapshot = dict(_sys.modules)
    try:
        for key in list(_sys.modules.keys()):
            if key == "cv2" or key.startswith("cv2.") or key == "numpy" or key.startswith("numpy."):
                del _sys.modules[key]
        frames = await parser._sample_and_ocr_frames(Path(fake_mp4))
    finally:
        _sys.modules.clear()
        _sys.modules.update(snapshot)
    assert frames == []


@pytest.mark.asyncio
async def test_ocr_frame_returns_empty_when_ocr_deps_missing(parser):
    frame_bytes = b"\x89PNG\r\n\x1a\nfake"
    assert await parser._ocr_frame(frame_bytes) == ""