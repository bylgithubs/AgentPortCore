from __future__ import annotations

import threading
import time
from collections import OrderedDict


class TTLCache[K, V]:
    """进程内 TTL LRU 缓存 (SDK 侧本地缓存, 7.17.3).

    - 命中且未过期直接返回;
    - grant/revoke 等写操作触发 clear(), 保证一致性 (短 TTL 兜底);
    - 线程安全 (asyncio 单线程内也安全, 跨线程用锁).
    """

    def __init__(self, max_size: int = 10000, ttl_seconds: int = 60) -> None:
        self._max_size = max(1, max_size)
        self._ttl = max(0, ttl_seconds)
        self._store: OrderedDict[K, tuple[float, V]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: K) -> V | None:
        if self._ttl <= 0:
            return None
        now = time.monotonic()
        with self._lock:
            item = self._store.get(key)
            if item is None:
                return None
            expires, value = item
            if expires < now:
                self._store.pop(key, None)
                return None
            self._store.move_to_end(key)
            return value

    def set(self, key: K, value: V) -> None:
        if self._ttl <= 0:
            return
        expires = time.monotonic() + self._ttl
        with self._lock:
            self._store[key] = (expires, value)
            self._store.move_to_end(key)
            while len(self._store) > self._max_size:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)
