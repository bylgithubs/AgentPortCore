from __future__ import annotations

from agentportcore.engine.infrastructure.observability.otel_tracer import traced
import json


class JsonParser:
    supported_extensions = [".json", ".jsonl"]

    @traced("parser.json", attr_keys=("file_path",))
    async def parse(self, file_path: str) -> str:
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except Exception:
            try:
                with open(file_path, "r", encoding="latin-1", errors="ignore") as f:
                    content = f.read()
            except Exception as exc:
                raise RuntimeError(f"Failed to read JSON {file_path}: {exc}") from exc

        if not content.strip():
            return ""

        ext = file_path.rsplit(".", 1)[-1].lower() if "." in file_path else ""

        if ext == "jsonl":
            return self._parse_jsonl(content)
        return self._parse_json(content)

    def _parse_jsonl(self, content: str) -> str:
        lines: list[str] = []
        for i, line in enumerate(content.splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                text = self._flatten(obj, prefix=f"[{i}]")
                if text.strip():
                    lines.append(text)
            except json.JSONDecodeError:
                if line:
                    lines.append(line)
        return "\n".join(lines)

    def _parse_json(self, content: str) -> str:
        try:
            obj = json.loads(content)
        except json.JSONDecodeError:
            return content

        text = self._flatten(obj, prefix="root")
        return text

    def _flatten(self, obj, prefix: str = "") -> str:
        parts: list[str] = []

        def _walk(node, pfx: str, depth: int = 0) -> None:
            if depth > 20:
                return
            if isinstance(node, dict):
                for k, v in node.items():
                    new_pfx = f"{pfx}.{k}" if pfx else k
                    if isinstance(v, (dict, list)):
                        _walk(v, new_pfx, depth + 1)
                    else:
                        val = str(v).strip()
                        if val:
                            parts.append(f"{new_pfx} = {val}")
            elif isinstance(node, list):
                for i, item in enumerate(node):
                    new_pfx = f"{pfx}[{i}]"
                    if isinstance(item, (dict, list)):
                        _walk(item, new_pfx, depth + 1)
                    else:
                        val = str(item).strip()
                        if val:
                            parts.append(f"{new_pfx} = {val}")
            else:
                val = str(node).strip()
                if val:
                    parts.append(f"{pfx} = {val}")

        _walk(obj, prefix)
        return "\n".join(parts)