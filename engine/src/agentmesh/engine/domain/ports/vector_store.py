from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

VectorFilterOp = Literal["eq", "neq", "gt", "lt", "gte", "lte", "in", "contains"]


@dataclass
class VectorFilter:
    field: str
    op: VectorFilterOp = "eq"
    value: Any = None


def validate_filters(filters: Any) -> list[VectorFilter]:
    if filters is None:
        return []
    if not isinstance(filters, dict):
        raise ValueError(f"filters must be a dict, got {type(filters).__name__}")

    allowed_ops = {"eq", "neq", "gt", "lt", "gte", "lte", "in", "contains"}
    result: list[VectorFilter] = []
    for field_name, cond in filters.items():
        if not isinstance(field_name, str) or not field_name:
            raise ValueError(f"filter field name must be non-empty str, got {field_name!r}")
        if isinstance(cond, dict):
            if len(cond) != 1:
                raise ValueError(f"filter {field_name!r} must have exactly one operator, got {list(cond.keys())}")
            op, value = next(iter(cond.items()))
            if op not in allowed_ops:
                raise ValueError(f"filter {field_name!r}: invalid op {op!r}, allowed={allowed_ops}")
            if op == "in" and not isinstance(value, (list, tuple, set)):
                raise ValueError(f"filter {field_name!r}: 'in' op requires a sequence, got {type(value).__name__}")
            result.append(VectorFilter(field=field_name, op=op, value=value))
        elif isinstance(cond, (str, int, float, bool)) or cond is None:
            result.append(VectorFilter(field=field_name, op="eq", value=cond))
        else:
            raise ValueError(f"filter {field_name!r}: unsupported value type {type(cond).__name__}")
    return result


@dataclass
class VectorHit:
    chunk_id: str
    content: str
    score: float
    kb_id: str | None = None
    uid: str | None = None
    file_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class VectorStorePort(Protocol):
    async def create_table(self, table_name: str, dim: int) -> None: ...
    async def ensure_index(self, table_name: str, index_type: str = "hnsw") -> None: ...

    async def upsert(
        self,
        table_name: str,
        rows: list[dict[str, Any]],
        *,
        dim: int,
    ) -> None: ...

    async def search(
        self,
        table_name: str,
        query_embedding: list[float],
        *,
        top_k: int = 10,
        dim: int,
        kb_ids: list[str] | None = None,
        uid: str | None = None,
        filters: dict[str, Any] | None = None,
    ) -> list[VectorHit]: ...

    async def delete_by_ids(self, table_name: str, ids: list[str]) -> None: ...
    async def soft_delete_by_kb(self, table_name: str, kb_id: str) -> None: ...
