from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ContentBlock:
    type: str
    storage_url: str | None = None
    mime: str | None = None
    text: str | None = None
    metadata: dict | None = None

    @classmethod
    def from_text(cls, content: str) -> ContentBlock:
        return cls(type="text", text=content, mime="text/plain")

    @classmethod
    def image(cls, storage_url: str, mime: str = "image/png") -> ContentBlock:
        return cls(type="image", storage_url=storage_url, mime=mime)

    def to_dict(self) -> dict:
        d: dict = {"type": self.type}
        if self.storage_url is not None:
            d["storage_url"] = self.storage_url
        if self.mime is not None:
            d["mime"] = self.mime
        if self.text is not None:
            d["text"] = self.text
        if self.metadata is not None:
            d["metadata"] = self.metadata
        return d
