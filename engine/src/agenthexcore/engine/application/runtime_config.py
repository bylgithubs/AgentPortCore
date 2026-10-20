from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agenthexcore.engine.domain.ports.runtime_config import RuntimeConfigPort


_provider: RuntimeConfigPort | None = None


def get_runtime_config() -> RuntimeConfigPort:
    if _provider is None:
        raise RuntimeError(
            "RuntimeConfigPort not initialized — call set_runtime_config() from application layer first"
        )
    return _provider


def set_runtime_config(provider: RuntimeConfigPort) -> None:
    global _provider
    _provider = provider