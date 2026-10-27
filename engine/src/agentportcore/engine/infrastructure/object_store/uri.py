from __future__ import annotations

from typing import Literal

ObjectStoreScheme = Literal["minio", "s3", "file"]

_SUPPORTED_SCHEMES: frozenset[str] = frozenset({"minio", "s3", "file"})


def is_object_store_uri(path: str | None) -> bool:
    if not path:
        return False
    if "://" not in path:
        return False
    scheme = path.split("://", 1)[0].lower()
    return scheme in _SUPPORTED_SCHEMES


def parse_object_store_uri(uri: str) -> tuple[str, str] | None:
    if "://" not in uri:
        return None
    scheme, rest = uri.split("://", 1)
    scheme = scheme.lower()
    if scheme not in _SUPPORTED_SCHEMES:
        return None
    if scheme == "file":
        if not rest:
            return None
        return scheme, rest
    parts = rest.split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    return parts[0], parts[1]


def extract_object_store_key(uri: str) -> str | None:
    parsed = parse_object_store_uri(uri)
    if parsed is None:
        return None
    return parsed[1]


def strip_object_store_scheme(uri: str) -> str:
    if "://" not in uri:
        return uri
    scheme, rest = uri.split("://", 1)
    if scheme.lower() in _SUPPORTED_SCHEMES:
        return rest
    return uri


def build_object_store_uri(key: str) -> str:
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    backend = s.object_store_backend
    if backend == "minio":
        return f"minio://{s.object_store_bucket}/{key}"
    if backend == "s3":
        return f"s3://{s.object_store_bucket}/{key}"
    return f"file://{key}"
