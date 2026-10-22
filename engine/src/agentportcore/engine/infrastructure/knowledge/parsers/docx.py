from __future__ import annotations

from agentportcore.engine.infrastructure.knowledge.parsers.base import BaseDocParser
from loguru import logger

from agentportcore.engine.infrastructure.observability.otel_tracer import traced


class DocxParser(BaseDocParser):
    @property
    def supported_extensions(self) -> list[str]:
        return [".docx"]

    @traced("parser.docx", attr_keys=("file_path",))
    async def parse(self, file_path: str) -> str:
        try:
            from docx import Document

            doc = Document(file_path)
            parts: list[str] = []
            for para in doc.paragraphs:
                if para.text.strip():
                    parts.append(para.text)
            for table in doc.tables:
                for row in table.rows:
                    row_text = " | ".join(cell.text.strip() for cell in row.cells)
                    if row_text.strip():
                        parts.append(row_text)
            return "\n".join(parts)
        except ImportError:
            logger.warning("python-docx not installed; DOCX parse unavailable")
            return ""
        except Exception as exc:
            logger.error(f"DOCX parse failed {file_path}: {exc}")
            return ""
