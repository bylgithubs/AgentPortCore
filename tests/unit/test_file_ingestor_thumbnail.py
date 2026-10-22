from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.fixture
def ingestor():
    from agentportcore.engine.infrastructure.knowledge.ingest import FileIngestor

    return FileIngestor()


@pytest.fixture
def tiny_png(tmp_path):
    import struct
    import zlib

    def chunk(t, d):
        return (
            struct.pack(">I", len(d))
            + t
            + d
            + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
        )

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw = b"\x00\xff\x00\x00"
    idat = zlib.compress(raw)
    data = sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")

    p = tmp_path / "photo.png"
    p.write_bytes(data)
    return str(p)


class TestContentTypeDetection:
    @pytest.mark.parametrize(
        "filename,expected",
        [
            ("a.png", "image"),
            ("b.jpg", "image"),
            ("c.webp", "image"),
            ("d.mp3", "audio"),
            ("e.wav", "audio"),
            ("f.mp4", "video"),
            ("g.mov", "video"),
            ("h.avi", "video"),
            ("i.pdf", "document"),
            ("j.docx", "document"),
            ("k.md", "document"),
            ("l.csv", "document"),
            ("m.json", "document"),
            ("n.html", "document"),
            ("o.xlsx", "document"),
            ("p.py", "text"),
            ("q.txt", "text"),
            ("r.unknown", "text"),
        ],
    )
    def test_detect_content_type(self, ingestor, filename, expected):
        assert ingestor._detect_content_type(filename) == expected

    @pytest.mark.parametrize(
        "filename,expected",
        [
            ("a.png", "image/png"),
            ("b.jpg", "image/jpeg"),
            ("c.mp4", "video/mp4"),
            ("d.mp3", "audio/mpeg"),
            ("e.pdf", "application/pdf"),
            ("f.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            ("g.md", "text/markdown"),
            ("h.unknown_without_ext", None),
        ],
    )
    def test_guess_mime(self, ingestor, filename, expected):
        result = ingestor._guess_mime(filename)
        assert result == expected or (
            expected is not None and result is not None and result.startswith(expected.split("/")[0])
        )


class TestMaybeGenerateThumbnail:
    @pytest.mark.asyncio
    async def test_non_image_video_returns_none_without_any_deps(self, ingestor):
        url = await ingestor._maybe_generate_thumbnail("/tmp/a.pdf", "kb-1", "document")
        assert url is None

    @pytest.mark.asyncio
    async def test_plain_text_returns_none(self, ingestor):
        url = await ingestor._maybe_generate_thumbnail("/tmp/a.py", "kb-1", "text")
        assert url is None

    @pytest.mark.asyncio
    async def test_image_thumbnail_happy_path(self, ingestor, tiny_png):
        fake_store = MagicMock()
        fake_store.put = AsyncMock(return_value="s3://agentportcore-kb-files/kb-1/thumbs/photo.thumb.png")

        with patch(
            "agentportcore.engine.infrastructure.object_store.factory.get_object_store",
            return_value=fake_store,
        ):
            url = await ingestor._maybe_generate_thumbnail(tiny_png, "kb-1", "image")

        assert url == "s3://agentportcore-kb-files/kb-1/thumbs/photo.thumb.png"
        fake_store.put.assert_called_once()
        args = fake_store.put.call_args[0]
        assert "kb/kb-1/thumbs/photo.thumb.png" == args[0]
        assert isinstance(args[1], bytes)
        assert len(args[1]) > 0

    @pytest.mark.asyncio
    async def test_image_without_pil_fallback_to_none(self, ingestor, tiny_png, monkeypatch):
        snapshot = dict(sys.modules)
        try:
            for key in list(sys.modules.keys()):
                if key == "PIL" or key.startswith("PIL."):
                    del sys.modules[key]
            from agentportcore.engine.infrastructure.knowledge.ingest import FileIngestor
            fi2 = FileIngestor()
            url = await fi2._maybe_generate_thumbnail(tiny_png, "kb-1", "image")
            assert url is None
        finally:
            sys.modules.clear()
            sys.modules.update(snapshot)

    @pytest.mark.asyncio
    async def test_store_put_exception_fallback_to_none(self, ingestor, tiny_png):
        fake_store = MagicMock()
        fake_store.put = AsyncMock(side_effect=RuntimeError("minio down"))

        with patch(
            "agentportcore.engine.infrastructure.object_store.factory.get_object_store",
            return_value=fake_store,
        ):
            url = await ingestor._maybe_generate_thumbnail(tiny_png, "kb-1", "image")

        assert url is None

    @pytest.mark.asyncio
    async def test_video_without_opencv_fallback_to_none(self, ingestor, tmp_path, monkeypatch):
        fake_video = tmp_path / "clip.mp4"
        fake_video.write_bytes(b"fake")

        snapshot = dict(sys.modules)
        try:
            for key in list(sys.modules.keys()):
                if key == "cv2" or key.startswith("cv2.") or key == "numpy" or key.startswith("numpy."):
                    del sys.modules[key]
            url = await ingestor._maybe_generate_thumbnail(
                str(fake_video), "kb-1", "video"
            )
            assert url is None
        finally:
            sys.modules.clear()
            sys.modules.update(snapshot)

    @pytest.mark.asyncio
    async def test_object_store_factory_raises_fallback_to_none(self, ingestor, tiny_png):
        with patch(
            "agentportcore.engine.infrastructure.object_store.factory.get_object_store",
            side_effect=ImportError("no object store"),
        ):
            url = await ingestor._maybe_generate_thumbnail(tiny_png, "kb-1", "image")
        assert url is None