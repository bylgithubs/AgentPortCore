from __future__ import annotations

from pathlib import Path

from agenthexcore.engine.infrastructure.knowledge.parsers.base import BaseDocParser


class AudioParser(BaseDocParser):
    SUPPORTED_EXT = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"}

    @property
    def supported_extensions(self) -> list[str]:
        return sorted(self.SUPPORTED_EXT)

    async def parse(self, file_path: str) -> str:
        path = Path(file_path)
        return f"[audio:{path.name} transcription unavailable - install faster-whisper or funasr]"
