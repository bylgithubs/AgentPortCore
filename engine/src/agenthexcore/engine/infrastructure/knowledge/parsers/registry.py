from __future__ import annotations

import mimetypes
import os
from typing import TYPE_CHECKING

from loguru import logger

from agenthexcore.engine.infrastructure.observability.otel_tracer import traced

if TYPE_CHECKING:
    from agenthexcore.engine.domain.ports.doc_parser import DocParserPort
    from agenthexcore.engine.infrastructure.knowledge.parsers.base import BaseDocParser

_MIME_TO_EXT: dict[str, str] = {
    "application/pdf": ".pdf",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/html": ".html",
    "text/csv": ".csv",
    "application/json": ".json",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/ogg": ".ogg",
}


class ParserRegistry:
    _instance: ParserRegistry | None = None

    def __init__(self) -> None:
        self._parsers: dict[str, BaseDocParser] = {}
        self._mime_overrides: dict[str, str] = {}

    @classmethod
    def get(cls) -> ParserRegistry:
        if cls._instance is None:
            cls._instance = ParserRegistry()
            cls._instance._register_builtins()
            cls._instance._register_extensions()
        return cls._instance

    def _register_builtins(self) -> None:
        from agenthexcore.engine.infrastructure.knowledge.parsers.audio_parser import AudioParser
        from agenthexcore.engine.infrastructure.knowledge.parsers.docx import DocxParser
        from agenthexcore.engine.infrastructure.knowledge.parsers.image_parser import ImageParser
        from agenthexcore.engine.infrastructure.knowledge.parsers.pdf import PdfParser
        from agenthexcore.engine.infrastructure.knowledge.parsers.plain import PlainTextParser
        from agenthexcore.engine.infrastructure.knowledge.parsers.video_parser import VideoParser

        self.register(PlainTextParser())
        self.register(PdfParser())
        self.register(DocxParser())
        self.register(ImageParser())
        self.register(AudioParser())
        self.register(VideoParser())

    def _register_extensions(self) -> None:
        try:
            from agenthexcore.engine.config.settings import get_settings

            s = get_settings()
            ext_paths = s.knowledge_parser_extensions or []
        except Exception:
            return

        for entry in ext_paths:
            try:
                import importlib

                if isinstance(entry, str):
                    mod_path, cls_name = entry.rsplit(":", 1)
                    mod = importlib.import_module(mod_path)
                    cls = getattr(mod, cls_name)
                    self.register(cls())
                elif isinstance(entry, dict):
                    mod_path = entry["module"]
                    cls_name = entry["class"]
                    mime = entry.get("mime")
                    mod = importlib.import_module(mod_path)
                    cls = getattr(mod, cls_name)
                    instance = cls()
                    self.register(instance)
                    if mime:
                        self._mime_overrides[mime] = (
                            instance.supported_extensions[0] if instance.supported_extensions else mime
                        )
            except Exception as exc:
                logger.warning(f"ParserRegistry: failed to load extension {entry}: {exc}")

    def register(self, parser: BaseDocParser) -> None:
        for ext in parser.supported_extensions:
            self._parsers[ext.lower()] = parser
            logger.debug(f"ParserRegistry: registered {parser.__class__.__name__} for {ext}")

    def get_by_extension(self, file_path_or_ext: str) -> BaseDocParser | None:
        ext = os.path.splitext(file_path_or_ext)[1].lower() if "." in file_path_or_ext else file_path_or_ext.lower()
        if not ext.startswith("."):
            ext = f".{ext}"
        return self._parsers.get(ext)

    def get_by_mime(self, mime_type: str) -> BaseDocParser | None:
        ext = self._mime_overrides.get(mime_type) or _MIME_TO_EXT.get(mime_type)
        if ext:
            return self._parsers.get(ext)
        guessed = mimetypes.guess_extension(mime_type)
        if guessed:
            return self._parsers.get(guessed.lower())
        return None

    def get_by_file(self, file_path: str) -> BaseDocParser | None:
        parser = self.get_by_extension(file_path)
        if parser is not None:
            return parser
        mime, _ = mimetypes.guess_type(file_path)
        if mime:
            return self.get_by_mime(mime)
        return None

    @property
    def registered_extensions(self) -> list[str]:
        return sorted(self._parsers.keys())

    @property
    def registered_mimes(self) -> list[str]:
        return sorted(_MIME_TO_EXT.keys())


@traced("parsers.get_parser", attr_keys=("file_path",))
def get_parser(file_path: str) -> DocParserPort | None:
    return ParserRegistry.get().get_by_file(file_path)


def get_parser_by_mime(mime_type: str) -> DocParserPort | None:
    return ParserRegistry.get().get_by_mime(mime_type)


def list_registered() -> dict[str, list[str]]:
    reg = ParserRegistry.get()
    return {"extensions": reg.registered_extensions, "mimes": reg.registered_mimes}