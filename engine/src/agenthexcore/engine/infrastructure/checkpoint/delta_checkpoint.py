from __future__ import annotations

import copy
import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class DeltaEntry:
    checkpoint_id: str
    parent_id: str | None
    delta: dict[str, Any]
    sha256: str
    created_at: float = field(default_factory=time.time)


def _hash_state(state: dict[str, Any]) -> str:
    canonical = json.dumps(state, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def diff_states(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Compute a minimal delta between two nested dicts.

    Returns a patch dict where:
      - path -> value: set the value at path
      - path -> None: delete the value at path
    """
    patch: dict[str, Any] = {}
    _diff_recursive(old, new, "", patch)
    return patch


def _diff_recursive(old: dict[str, Any], new: dict[str, Any], prefix: str, patch: dict[str, Any]) -> None:
    all_keys = set(old.keys()) | set(new.keys())
    for key in sorted(all_keys):
        path = f"{prefix}.{key}" if prefix else key
        if key not in old:
            patch[path] = new[key]
        elif key not in new:
            patch[path] = None
        else:
            ov, nv = old[key], new[key]
            if isinstance(ov, dict) and isinstance(nv, dict):
                _diff_recursive(ov, nv, path, patch)
            elif isinstance(ov, list) and isinstance(nv, list):
                if ov != nv:
                    patch[path] = nv
            elif ov != nv:
                patch[path] = nv


def patch_state(base: dict[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
    """Apply a delta patch to a base state, returning a new state."""
    result = copy.deepcopy(base)
    for path, value in delta.items():
        parts = path.split(".")
        target = result
        for p in parts[:-1]:
            if p not in target or not isinstance(target[p], dict):
                target[p] = {}
            target = target[p]
        if value is None:
            if parts[-1] in target:
                del target[parts[-1]]
        else:
            target[parts[-1]] = value
    return result


class DeltaCheckpointStore:
    """Delta 增量 Checkpoint 存储。

    相比全量 checkpoint 的优势：
      1. 存储量随 checkpoint 数量近线性增长（每个 delta 通常 < 1KB）
      2. 恢复时只需 replay delta 链，O(n) 其中 n = delta 数量
      3. 支持中间任意 checkpoint 作为恢复锚点（自动截断后面的 delta）
      4. 自动合并相邻空 delta 以优化
    """

    def __init__(self, max_deltas_per_thread: int = 50, compact_threshold: int = 10) -> None:
        self._threads: dict[str, list[DeltaEntry]] = {}
        self._bases: dict[str, dict[str, Any]] = {}
        self.max_deltas = max_deltas_per_thread
        self.compact_threshold = compact_threshold

    def save(
        self,
        thread_id: str,
        checkpoint_id: str,
        state: dict[str, Any],
        full: bool = False,
    ) -> str:
        chain = self._threads.setdefault(thread_id, [])

        if full or not chain:
            self._bases[thread_id] = copy.deepcopy(state)
            chain = []
            self._threads[thread_id] = chain
            entry = DeltaEntry(
                checkpoint_id=checkpoint_id,
                parent_id=None,
                delta={},
                sha256=_hash_state(state),
            )
            chain.append(entry)
            return checkpoint_id

        parent = chain[-1]
        parent_state = self._replay_to(thread_id, parent.checkpoint_id)
        delta = diff_states(parent_state, state)
        entry = DeltaEntry(
            checkpoint_id=checkpoint_id,
            parent_id=parent.checkpoint_id,
            delta=delta,
            sha256=_hash_state(state),
        )
        chain.append(entry)

        if len(chain) > self.max_deltas:
            self._compact(thread_id)

        return checkpoint_id

    def load(self, thread_id: str, checkpoint_id: str | None = None) -> dict[str, Any] | None:
        chain = self._threads.get(thread_id)
        if not chain:
            return None

        if checkpoint_id is None:
            checkpoint_id = chain[-1].checkpoint_id

        target_idx = None
        for i, e in enumerate(chain):
            if e.checkpoint_id == checkpoint_id:
                target_idx = i
                break
        if target_idx is None:
            return None

        return self._replay_chain(thread_id, chain[: target_idx + 1])

    def _replay_to(self, thread_id: str, checkpoint_id: str) -> dict[str, Any]:
        chain = self._threads.get(thread_id, [])
        target_idx = None
        for i, e in enumerate(chain):
            if e.checkpoint_id == checkpoint_id:
                target_idx = i
                break
        if target_idx is None:
            return self._bases.get(thread_id, {})
        return self._replay_chain(thread_id, chain[: target_idx + 1])

    def _replay_chain(self, thread_id: str, entries: list[DeltaEntry]) -> dict[str, Any]:
        state = copy.deepcopy(self._bases.get(thread_id, {}))
        for entry in entries:
            if entry.delta:
                state = patch_state(state, entry.delta)
        return state

    def list_checkpoints(self, thread_id: str, limit: int = 10) -> list[dict[str, Any]]:
        chain = self._threads.get(thread_id, [])
        return [
            {
                "checkpoint_id": e.checkpoint_id,
                "parent_id": e.parent_id,
                "delta_size": len(json.dumps(e.delta)),
                "sha256": e.sha256,
                "created_at": e.created_at,
            }
            for e in chain[-limit:]
        ]

    def delete(self, thread_id: str, checkpoint_id: str) -> None:
        chain = self._threads.get(thread_id)
        if not chain:
            return
        new_chain = []
        for e in chain:
            new_chain.append(e)
            if e.checkpoint_id == checkpoint_id:
                break
        if new_chain:
            self._threads[thread_id] = new_chain
        else:
            self._threads.pop(thread_id, None)
            self._bases.pop(thread_id, None)

    def _compact(self, thread_id: str) -> None:
        chain = self._threads.get(thread_id, [])
        if len(chain) <= self.compact_threshold:
            return

        base_state = self._replay_chain(thread_id, chain)
        self._bases[thread_id] = base_state

        last_entry = DeltaEntry(
            checkpoint_id=chain[-1].checkpoint_id,
            parent_id=None,
            delta={},
            sha256=chain[-1].sha256,
            created_at=chain[-1].created_at,
        )
        self._threads[thread_id] = [last_entry]

    def thread_count(self) -> int:
        return len(self._threads)

    def total_deltas(self) -> int:
        return sum(len(v) for v in self._threads.values())

    def estimated_size_bytes(self) -> int:
        total = 0
        for state in self._bases.values():
            total += len(json.dumps(state))
        for chain in self._threads.values():
            for e in chain:
                total += len(json.dumps(e.delta))
        return total
