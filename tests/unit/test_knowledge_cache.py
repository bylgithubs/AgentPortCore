from __future__ import annotations

import asyncio

import pytest
from agentportcore.engine.infrastructure.knowledge.cache import (
    _MemoryCache,
    _MemoryLock,
    make_cache_key,
)


class TestMemoryCacheBasic:
    @pytest.mark.asyncio
    async def test_get_set(self):
        c = _MemoryCache(max_size=3)
        await c.set("k1", "v1", ttl=60)
        await c.set("k2", {"a": 1})
        assert await c.get("k1") == "v1"
        assert await c.get("k2") == {"a": 1}
        assert await c.get("nonexistent") is None

    @pytest.mark.asyncio
    async def test_ttl_expiration(self):
        c = _MemoryCache()
        await c.set("exp", "val", ttl=1)
        assert await c.get("exp") == "val"
        await asyncio.sleep(1.1)
        assert await c.get("exp") is None

    @pytest.mark.asyncio
    async def test_lru_eviction(self):
        c = _MemoryCache(max_size=3)
        for i in range(5):
            await c.set(f"k{i}", f"v{i}")
        assert len(c._data) == 3
        for expected in ["k2", "k3", "k4"]:
            assert expected in c._data

    @pytest.mark.asyncio
    async def test_lru_reorder_on_access(self):
        c = _MemoryCache(max_size=2)
        await c.set("k1", "v1")
        await c.set("k2", "v2")
        await c.get("k1")
        await c.set("k3", "v3")
        assert await c.get("k1") == "v1"
        assert await c.get("k2") is None
        assert await c.get("k3") == "v3"

    @pytest.mark.asyncio
    async def test_delete_by_prefix_targeted(self):
        c = _MemoryCache()
        await c.set("orchk:kb:kb1:search:a", "h1")
        await c.set("orchk:kb:kb1:search:b", "h2")
        await c.set("orchk:kb:kb2:search:c", "h3")
        await c.set("other", "keep")
        await c.delete_by_prefix("orchk:kb:kb1:")
        assert await c.get("orchk:kb:kb1:search:a") is None
        assert await c.get("orchk:kb:kb1:search:b") is None
        assert await c.get("orchk:kb:kb2:search:c") == "h3"
        assert await c.get("other") == "keep"

    @pytest.mark.asyncio
    async def test_delete_single_key(self):
        c = _MemoryCache()
        await c.set("k", "v")
        await c.delete("k")
        assert await c.get("k") is None

    @pytest.mark.asyncio
    async def test_memory_lock_context_manager(self):
        lock = _MemoryLock()
        async with lock:
            pass


class TestMakeCacheKey:
    def test_format_with_kb_id(self):
        k = make_cache_key("kb", "kb1", "search", "hello", "hybrid", 10, kb_id="kb1")
        assert k.startswith("orchk:kb:kb1:search:")
        assert len(k.split(":")[-1]) == 16

    def test_deterministic(self):
        args = dict(kb_id="kb1")
        k1 = make_cache_key("kb", "kb1", "search", "hello", "hybrid", 10, **args)
        k2 = make_cache_key("kb", "kb1", "search", "hello", "hybrid", 10, **args)
        assert k1 == k2

    def test_different_kb_id_different_key(self):
        k1 = make_cache_key("search", "q", kb_id="kb1")
        k2 = make_cache_key("search", "q", kb_id="kb2")
        assert k1 != k2

    def test_without_kb_id(self):
        k = make_cache_key("search", "q")
        assert k.startswith("orchk:")
        assert not k.startswith("orchk:kb:")


class TestCacheInvalidationChain:
    """端到端测试：invalidate_kb_cache 正确清理目标 KB 缓存"""

    @pytest.mark.asyncio
    async def test_invalidate_single_kb(self):
        import agentportcore.engine.infrastructure.knowledge.cache as cm

        cm._cache = _MemoryCache()
        cm._cache_enabled = True
        try:
            c = cm.get_cache()
            await c.set("orchk:kb:kb_t:search:a", "cached")
            await c.set("orchk:kb:kb_t:search:b", "cached2")
            await c.set("orchk:kb:kb_o:search:c", "untouched")
            await cm.invalidate_kb_cache("kb_t")
            assert await c.get("orchk:kb:kb_t:search:a") is None
            assert await c.get("orchk:kb:kb_t:search:b") is None
            assert await c.get("orchk:kb:kb_o:search:c") == "untouched"
        finally:
            cm._cache = None
            cm._cache_enabled = False

    @pytest.mark.asyncio
    async def test_multi_kb_isolation(self):
        import agentportcore.engine.infrastructure.knowledge.cache as cm

        cm._cache = _MemoryCache()
        cm._cache_enabled = True
        try:
            c = cm.get_cache()
            for kb in ["kb_a", "kb_b", "kb_c"]:
                await c.set(make_cache_key("s", "t", kb_id=kb), f"hit_{kb}")
            await cm.invalidate_kb_cache("kb_b")
            assert await c.get(make_cache_key("s", "t", kb_id="kb_a")) == "hit_kb_a"
            assert await c.get(make_cache_key("s", "t", kb_id="kb_b")) is None
            assert await c.get(make_cache_key("s", "t", kb_id="kb_c")) == "hit_kb_c"
        finally:
            cm._cache = None
            cm._cache_enabled = False

    @pytest.mark.asyncio
    async def test_invalidate_empty_kb_no_error(self):
        import agentportcore.engine.infrastructure.knowledge.cache as cm

        cm._cache = _MemoryCache()
        cm._cache_enabled = True
        try:
            await cm.invalidate_kb_cache("nonexistent_kb")
        finally:
            cm._cache = None
            cm._cache_enabled = False


class TestCacheKeySemantics:
    """验证 engine.search 使用的 cache_key 格式与 invalidate 前缀匹配"""

    def test_engine_key_prefix_matches_invalidate_prefix(self):
        kb_id = "kb_123"
        engine_key = make_cache_key(
            "kb",
            kb_id,
            "search",
            "what is ai",
            "hybrid",
            10,
            str({"tag": "ml"}),
            kb_id=kb_id,
        )
        invalidate_prefix = f"orchk:kb:{kb_id}:"
        assert engine_key.startswith(invalidate_prefix)
