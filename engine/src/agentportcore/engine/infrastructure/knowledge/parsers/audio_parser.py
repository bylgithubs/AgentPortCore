from __future__ import annotations

from pathlib import Path

from agentportcore.engine.infrastructure.knowledge.parsers.base import BaseDocParser
from agentportcore.engine.infrastructure.observability.otel_tracer import traced


class AudioParser(BaseDocParser):
    SUPPORTED_EXT = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".webm", ".opus"}

    @property
    def supported_extensions(self) -> list[str]:
        return sorted(self.SUPPORTED_EXT)

    @traced("parser.audio", attr_keys=("file_path",))
    async def parse(self, file_path: str) -> str:
        path = Path(file_path)
        if not path.exists():
            return f"[audio:{path.name} file not found]"

        result = await self._faster_whisper_parse(path)
        if result is not None:
            return result

        result = await self._funasr_api_parse(path)
        if result is not None:
            return result

        result = await self._whisper_api_parse(path)
        if result is not None:
            return result

        return f"[audio:{path.name} transcription unavailable - install faster-whisper, configure FUNASR_API_URL or WHISPER_API_URL]"

    @staticmethod
    async def _faster_whisper_parse(path: Path) -> str | None:
        try:
            from faster_whisper import WhisperModel  # type: ignore

            model = WhisperModel("small", device="cpu", compute_type="int8")
            segments, _info = model.transcribe(str(path))
            lines = [seg.text.strip() for seg in segments]
            return "\n".join(lines).strip()
        except ImportError:
            return None
        except Exception as exc:
            return f"[faster-whisper:{path.name} failed: {exc}]"

    @staticmethod
    async def _funasr_api_parse(path: Path) -> str | None:
        import os

        funasr_url = os.environ.get("FUNASR_API_URL") or os.environ.get("ASR_ENDPOINT")
        if not funasr_url:
            return None
        try:
            import httpx

            with path.open("rb") as f:
                async with httpx.AsyncClient(timeout=120) as client:
                    resp = await client.post(
                        f"{funasr_url.rstrip('/')}/transcribe",
                        files={"audio": (path.name, f)},
                    )
            if resp.status_code == 200:
                payload = resp.json()
                return (
                    payload.get("text", "")
                    or payload.get("transcript", "")
                    or str(payload)
                ).strip()
        except Exception:
            return None
        return None

    @staticmethod
    async def _whisper_api_parse(path: Path) -> str | None:
        import os

        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            return None
        try:
            import httpx

            with path.open("rb") as f:
                async with httpx.AsyncClient(timeout=120) as client:
                    resp = await client.post(
                        "https://api.openai.com/v1/audio/transcriptions",
                        headers={"Authorization": f"Bearer {api_key}"},
                        data={"model": os.environ.get("WHISPER_MODEL", "whisper-1")},
                        files={"file": (path.name, f)},
                    )
            if resp.status_code == 200:
                return resp.json().get("text", "").strip()
        except Exception:
            return None
        return None
