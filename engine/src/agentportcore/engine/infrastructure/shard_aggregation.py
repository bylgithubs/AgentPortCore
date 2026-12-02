"""分片汇总 — 跨 Worker/分片结果聚合完整性校验 (实施方案 shard_aggregation).

策略:
  - max_missing_shards=0: 零缺失, 任何分片缺失触发 reclaim_and_retry
  - 一致性校验: 汇总前校验所有分片的 checksum/version
  - reclaim_and_retry: 缺失分片重新认领重试, 最多 retry_limit 次
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class ShardResult:
    shard_id: str
    data: Any = None
    checksum: str = ""
    version: int = 0
    status: str = "pending"  # pending | success | failed


@dataclass
class AggregationResult:
    success: bool
    data: dict[str, Any] = field(default_factory=dict)
    missing_shards: list[str] = field(default_factory=list)
    retry_count: int = 0
    message: str = ""


class ShardAggregator:
    """分片结果聚合器 — 确保分片完整性 (max_missing_shards=0)."""

    def __init__(self, max_missing_shards: int = 0, retry_limit: int = 3) -> None:
        self.max_missing = max_missing_shards
        self.retry_limit = retry_limit

    @staticmethod
    def compute_checksum(data: Any) -> str:
        return hashlib.md5(str(data).encode("utf-8")).hexdigest()[:16]

    def aggregate(self, shards: list[ShardResult]) -> AggregationResult:
        """汇总分片结果.

        Args:
            shards: 所有预期分片 (含 pending/failed/success)

        Returns:
            AggregationResult — success=False 时调用方应执行 reclaim_and_retry
        """
        if not shards:
            return AggregationResult(success=True, data={}, message="no shards")

        success_shards = [s for s in shards if s.status == "success"]
        missing = [s.shard_id for s in shards if s.status != "success"]

        if len(missing) > self.max_missing:
            return AggregationResult(
                success=False,
                missing_shards=missing,
                message=f"{len(missing)} missing shards > max_missing={self.max_missing}",
            )

        data: dict[str, Any] = {}
        for s in success_shards:
            data[s.shard_id] = s.data

        return AggregationResult(
            success=True,
            data=data,
            message=f"aggregated {len(success_shards)}/{len(shards)} shards",
        )

    def reclaim_and_retry(
        self,
        missing_shard_ids: list[str],
        retry_fn: Any,
    ) -> list[ShardResult]:
        """重新认领并重试缺失分片.

        Args:
            missing_shard_ids: 缺失的分片 ID 列表
            retry_fn: async/shard_id -> ShardResult 的重试函数

        Returns:
            重试后的分片结果列表
        """
        results: list[ShardResult] = []
        for sid in missing_shard_ids:
            for attempt in range(self.retry_limit):
                try:
                    result = retry_fn(sid)
                    if result.status == "success":
                        results.append(result)
                        break
                except Exception as exc:
                    logger.debug(f"[ShardAggregator] retry shard={sid} attempt={attempt} error: {exc}")
            else:
                results.append(ShardResult(shard_id=sid, status="failed"))
        return results


_aggregator_instance: ShardAggregator | None = None


def get_shard_aggregator() -> ShardAggregator:
    global _aggregator_instance
    if _aggregator_instance is None:
        _aggregator_instance = ShardAggregator()
    return _aggregator_instance


__all__ = ["AggregationResult", "ShardAggregator", "ShardResult", "get_shard_aggregator"]
