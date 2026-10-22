from __future__ import annotations

import pytest
from agentportcore.engine.domain.ports.vector_store import VectorStorePort

from tests.integration.knowledge_fakes import DictVectorStore


def test_dict_vector_store_implements_port():
    store: VectorStorePort = DictVectorStore()
    assert isinstance(store, VectorStorePort)


@pytest.mark.asyncio
async def test_dict_vector_store_upsert_and_search():
    store = DictVectorStore()
    await store.create_table("test_kb", dim=3)
    await store.ensure_index("test_kb")

    rows = [
        {"id": "a", "embedding": [1.0, 0.0, 0.0], "content": "doc A", "kb_id": "kb1", "uid": "u1", "is_deleted": False},
        {"id": "b", "embedding": [0.0, 1.0, 0.0], "content": "doc B", "kb_id": "kb1", "uid": "u1", "is_deleted": False},
        {"id": "c", "embedding": [0.9, 0.1, 0.0], "content": "doc C", "kb_id": "kb2", "uid": "u1", "is_deleted": False},
    ]
    await store.upsert("test_kb", rows, dim=3)

    hits = await store.search("test_kb", [1.0, 0.0, 0.0], top_k=2, dim=3)
    assert len(hits) == 2
    assert hits[0].chunk_id in ("a", "c")
    assert hits[0].score >= hits[1].score


@pytest.mark.asyncio
async def test_dict_vector_store_kb_filter():
    store = DictVectorStore()
    await store.create_table("test_kb", dim=2)

    rows = [
        {"id": "a", "embedding": [1.0, 0.0], "content": "a", "kb_id": "kb1", "is_deleted": False},
        {"id": "b", "embedding": [1.0, 0.0], "content": "b", "kb_id": "kb2", "is_deleted": False},
    ]
    await store.upsert("test_kb", rows, dim=2)

    hits = await store.search("test_kb", [1.0, 0.0], top_k=10, dim=2, kb_ids=["kb1"])
    assert len(hits) == 1
    assert hits[0].kb_id == "kb1"


@pytest.mark.asyncio
async def test_dict_vector_store_soft_delete():
    store = DictVectorStore()
    await store.create_table("test_kb", dim=2)
    rows = [
        {"id": "a", "embedding": [1.0, 0.0], "content": "a", "kb_id": "kb1", "is_deleted": False},
        {"id": "b", "embedding": [1.0, 0.0], "content": "b", "kb_id": "kb1", "is_deleted": False},
    ]
    await store.upsert("test_kb", rows, dim=2)
    await store.soft_delete_by_kb("test_kb", "kb1")

    hits = await store.search("test_kb", [1.0, 0.0], top_k=10, dim=2)
    assert len(hits) == 0


@pytest.mark.asyncio
async def test_dict_vector_store_delete_by_ids():
    store = DictVectorStore()
    await store.create_table("test_kb", dim=2)
    rows = [
        {"id": "a", "embedding": [1.0, 0.0], "content": "a", "is_deleted": False},
        {"id": "b", "embedding": [0.0, 1.0], "content": "b", "is_deleted": False},
    ]
    await store.upsert("test_kb", rows, dim=2)
    await store.delete_by_ids("test_kb", ["a"])

    hits = await store.search("test_kb", [1.0, 0.0], top_k=10, dim=2)
    assert len(hits) == 1
    assert hits[0].chunk_id == "b"


@pytest.mark.asyncio
async def test_dict_vector_store_empty_table():
    store = DictVectorStore()
    hits = await store.search("nonexistent", [1.0, 0.0], top_k=5, dim=2)
    assert hits == []


@pytest.mark.asyncio
async def test_dict_vector_store_dimension_compatibility():
    store = DictVectorStore()
    await store.create_table("test_kb", dim=768)

    rows_768 = [
        {"id": "d1", "embedding": [0.1] * 768, "content": "768-dim doc", "kb_id": "kb1", "is_deleted": False},
    ]
    await store.upsert("test_kb", rows_768, dim=768)
    hits = await store.search("test_kb", [0.1] * 768, top_k=3, dim=768)
    assert len(hits) == 1
    assert hits[0].chunk_id == "d1"
