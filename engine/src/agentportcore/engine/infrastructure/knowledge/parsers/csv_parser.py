from __future__ import annotations

from agentportcore.engine.infrastructure.observability.otel_tracer import traced
import csv
import io


class CsvParser:
    supported_extensions = [".csv", ".tsv"]

    @traced("parser.csv", attr_keys=("file_path",))
    async def parse(self, file_path: str) -> str:
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except Exception:
            try:
                with open(file_path, "r", encoding="latin-1", errors="ignore") as f:
                    content = f.read()
            except Exception as exc:
                raise RuntimeError(f"Failed to read CSV {file_path}: {exc}") from exc

        if not content.strip():
            return ""

        try:
            dialect = csv.Sniffer().sniff(content[:4096], delimiters=",;\t")
        except Exception:
            dialect = csv.excel

        reader = csv.reader(io.StringIO(content), dialect)
        rows: list[list[str]] = []
        for row in reader:
            cleaned = [str(cell or "").strip() for cell in row]
            if any(cleaned):
                rows.append(cleaned)

        if not rows:
            return ""

        header = rows[0]
        col_count = len(header)

        lines: list[str] = []
        lines.append("| " + " | ".join(header) + " |")
        lines.append("| " + " | ".join(["---"] * col_count) + " |")

        for row in rows[1:]:
            padded = row + [""] * (col_count - len(row))
            lines.append("| " + " | ".join(padded[:col_count]) + " |")

        return "\n".join(lines)