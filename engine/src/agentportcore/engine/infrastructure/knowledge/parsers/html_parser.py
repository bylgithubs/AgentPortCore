from __future__ import annotations

from agentportcore.engine.infrastructure.observability.otel_tracer import traced
import re


_STRIP_TAGS = re.compile(r"<script[^>]*>.*?</script>", re.DOTALL | re.IGNORECASE)
_STRIP_STYLES = re.compile(r"<style[^>]*>.*?</style>", re.DOTALL | re.IGNORECASE)
_STRIP_COMMENTS = re.compile(r"<!--.*?-->", re.DOTALL)
_STRIP_NOISE = re.compile(r"<(noscript|iframe|svg|canvas|form|input|nav|aside|footer|header)[^>]*>.*?</\1>", re.DOTALL | re.IGNORECASE)
_STRIP_TAGS_ANY = re.compile(r"<[^>]+>")
_COLLAPSE_WS = re.compile(r"[ \t]+")
_MULTI_NEWLINE = re.compile(r"\n{3,}")


def _extract_html(html: str) -> str:
    if not html:
        return ""

    text = html
    text = _STRIP_COMMENTS.sub(" ", text)
    text = _STRIP_TAGS.sub(" ", text)
    text = _STRIP_STYLES.sub(" ", text)
    text = _STRIP_NOISE.sub(" ", text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|section|article|header|footer|li|tr|blockquote|h[1-6])>", "\n", text, flags=re.IGNORECASE)
    text = _STRIP_TAGS_ANY.sub(" ", text)

    text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"&lt;", "<", text)
    text = re.sub(r"&gt;", ">", text)
    text = re.sub(r"&quot;", '"', text)
    text = re.sub(r"&#\d+;", " ", text)

    lines = [_COLLAPSE_WS.sub(" ", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line and len(line) > 1]

    text = "\n".join(lines)
    text = _MULTI_NEWLINE.sub("\n\n", text)
    return text.strip()


class HtmlParser:
    supported_extensions = [".html", ".htm"]

    @traced("parser.html", attr_keys=("file_path",))
    async def parse(self, file_path: str) -> str:
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except Exception:
            try:
                with open(file_path, "r", encoding="latin-1", errors="ignore") as f:
                    content = f.read()
            except Exception as exc:
                raise RuntimeError(f"Failed to read HTML file {file_path}: {exc}") from exc

        return _extract_html(content)