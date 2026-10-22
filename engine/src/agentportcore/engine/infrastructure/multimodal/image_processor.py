from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Iterable

from loguru import logger

from agentportcore.engine.infrastructure.observability.otel_tracer import traced


_IMAGE_EXTENSIONS: dict[str, str] = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
    ".bmp": "BMP",
    ".gif": "GIF",
    ".tiff": "TIFF",
    ".tif": "TIFF",
}

_MIME_TO_EXT: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/gif": ".gif",
    "image/tiff": ".tiff",
}


@dataclass
class ProcessedImage:
    data: bytes
    format: str
    width: int
    height: int
    mime_type: str
    original_bytes: int
    compressed_bytes: int


class ImageProcessor:
    """Local image pre-processing: normalize format, compress, produce thumbnail."""

    def __init__(
        self,
        *,
        max_pixels: int = 2048 * 2048,
        quality: int = 85,
        thumbnail_size: tuple[int, int] = (256, 256),
        compress_enabled: bool = True,
        force_format: str | None = None,
    ) -> None:
        self._max_pixels = max_pixels
        self._quality = max(1, min(100, quality))
        self._thumbnail_size = thumbnail_size
        self._compress_enabled = compress_enabled
        self._force_format = force_format

    @staticmethod
    def is_image_filename(name: str) -> bool:
        lower = name.lower()
        return any(lower.endswith(ext) for ext in _IMAGE_EXTENSIONS)

    @staticmethod
    def mime_from_ext(ext: str) -> str:
        return _MIME_TO_EXT.get(ext.lower(), "image/png")

    @traced("multimodal.image_process", attr_keys=("raw", "filename_hint"))
    def process(self, raw: bytes, filename_hint: str | None = None) -> ProcessedImage:
        from PIL import Image, ImageOps

        original_bytes = len(raw)
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)

        src_ext = ""
        if filename_hint:
            for ext in _IMAGE_EXTENSIONS:
                if filename_hint.lower().endswith(ext):
                    src_ext = ext
                    break

        target_format = self._force_format or _IMAGE_EXTENSIONS.get(src_ext, img.format or "JPEG")
        target_format = target_format.upper()
        if target_format == "JPEG" and img.mode not in ("RGB", "L"):
            img = img.convert("RGB")

        if self._compress_enabled:
            w, h = img.size
            pixels = w * h
            if pixels > self._max_pixels:
                scale = (self._max_pixels / pixels) ** 0.5
                new_w = max(1, int(w * scale))
                new_h = max(1, int(h * scale))
                img = img.resize((new_w, new_h), Image.LANCZOS)
                logger.debug(f"ImageProcessor: resized {w}x{h} -> {new_w}x{new_h} to fit max_pixels={self._max_pixels}")

        out = io.BytesIO()
        save_kwargs: dict = {"format": target_format}
        if target_format in ("JPEG", "WEBP", "TIFF"):
            save_kwargs["quality"] = self._quality
        if target_format == "PNG":
            save_kwargs["optimize"] = True
        img.save(out, **save_kwargs)
        data = out.getvalue()

        ext_for_mime = f".{target_format.lower()}"
        mime = self.mime_from_ext(ext_for_mime)

        return ProcessedImage(
            data=data,
            format=target_format,
            width=img.width,
            height=img.height,
            mime_type=mime,
            original_bytes=original_bytes,
            compressed_bytes=len(data),
        )

    @traced("multimodal.image_thumbnail", attr_keys=("raw", "filename_hint"))
    def thumbnail(self, raw: bytes, filename_hint: str | None = None) -> ProcessedImage:
        from PIL import Image

        processed = self.process(raw, filename_hint)
        img = Image.open(io.BytesIO(processed.data))
        img.thumbnail(self._thumbnail_size)
        out = io.BytesIO()
        fmt = processed.format if processed.format != "GIF" else "PNG"
        img.save(out, format=fmt)
        data = out.getvalue()
        return ProcessedImage(
            data=data,
            format=fmt,
            width=img.width,
            height=img.height,
            mime_type=self.mime_from_ext(f".{fmt.lower()}"),
            original_bytes=processed.original_bytes,
            compressed_bytes=len(data),
        )