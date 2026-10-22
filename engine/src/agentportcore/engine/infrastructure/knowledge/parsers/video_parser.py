"""Video parser — extract audio track for ASR + sample frames for OCR.

Fallback chain:
  1. funasr_api / faster_whisper  (audio transcribe)
  2. rapidocr / mineru_api / pytesseract  (frame OCR)

Requires ffmpeg to extract audio. OCR step is optional — if cv2/rapidocr
are both unavailable, only the audio transcript is returned.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from loguru import logger

from agentportcore.engine.infrastructure.observability.otel_tracer import traced

from agentportcore.engine.infrastructure.knowledge.parsers.base import BaseDocParser


class VideoParser(BaseDocParser):
    SUPPORTED_EXT = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm", ".flv", ".wmv"}

    @property
    def supported_extensions(self) -> list[str]:
        return sorted(self.SUPPORTED_EXT)

    @traced("parser.video", attr_keys=("file_path",))
    async def parse(self, file_path: str) -> str:
        path = Path(file_path)
        if not path.exists():
            return f"[video:{path.name} file not found]"

        audio_text = await self._extract_and_transcribe(path)
        frame_texts = await self._sample_and_ocr_frames(path, max_frames=5)

        parts: list[str] = []
        if audio_text:
            parts.append(audio_text)
        if frame_texts:
            parts.append("--- visual content ---\n" + "\n".join(frame_texts))

        if not parts:
            return f"[video:{path.name} no audio track available and OCR failed]"

        return "\n\n".join(parts)

    @staticmethod
    async def _extract_and_transcribe(video_path: Path) -> str:
        audio_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                audio_path = Path(tmp.name)

            result = subprocess.run(
                [
                    "ffmpeg", "-y", "-i", str(video_path),
                    "-vn", "-acodec", "pcm_s16le",
                    "-ar", "16000", "-ac", "1",
                    str(audio_path),
                ],
                capture_output=True, text=True, timeout=120,
            )
            if result.returncode != 0 or not audio_path.exists():
                logger.debug(f"ffmpeg extract failed for {video_path.name}: {result.stderr[:200]}")
                return ""

            from agentportcore.engine.infrastructure.knowledge.parsers.audio_parser import AudioParser

            return await AudioParser()._faster_whisper_parse(audio_path) or \
                   await AudioParser()._funasr_api_parse(audio_path) or \
                   await AudioParser()._whisper_api_parse(audio_path) or ""
        except FileNotFoundError:
            logger.debug("ffmpeg not found, skip video audio extraction")
            return ""
        except Exception as exc:
            logger.debug(f"video transcribe failed: {exc}")
            return ""
        finally:
            if audio_path and audio_path.exists():
                try:
                    audio_path.unlink()
                except OSError:
                    pass

    @staticmethod
    async def _sample_and_ocr_frames(video_path: Path, max_frames: int = 5) -> list[str]:
        try:
            import cv2  # type: ignore
            import numpy as np  # type: ignore
        except ImportError:
            return []

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            return []

        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = cap.get(cv2.CAP_PROP_FPS) or 1.0
        if total <= 0:
            cap.release()
            return []

        interval = max(1, total // max_frames)
        frame_texts: list[str] = []
        idx = 0

        while idx < total and len(frame_texts) < max_frames:
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok:
                break
            try:
                ok2, buf = cv2.imencode(".png", frame)
                if ok2:
                    ocr = await VideoParser._ocr_frame(buf.tobytes())
                    if ocr and len(ocr.strip()) > 3:
                        frame_texts.append(f"[frame@{idx/fps:.1f}s] {ocr.strip()}")
            except Exception:
                pass
            idx += interval

        cap.release()
        return frame_texts

    @staticmethod
    async def _ocr_frame(frame_bytes: bytes) -> str:
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            ocr = RapidOCR()
            result, _elapsed = ocr(frame_bytes)
            if result:
                return "\n".join(line[1] for line in result)
        except ImportError:
            pass
        except Exception:
            pass

        try:
            import pytesseract  # type: ignore
            from PIL import Image  # type: ignore
            import io

            img = Image.open(io.BytesIO(frame_bytes))
            return pytesseract.image_to_string(img, lang="eng+chi_sim")
        except ImportError:
            pass
        except Exception:
            pass

        return ""