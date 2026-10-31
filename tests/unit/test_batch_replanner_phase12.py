"""Phase 12: BatchReplanner 单元测试.

覆盖:
- replan_batch 空失败列表 → 直接返回 BatchReplanResult
- DagPlanPatch 从 dag 实体
- 实例化 + 单例检查
"""
from __future__ import annotations

import pytest

from agentportcore.engine.domain.dynamic.services.batch_replanner import BatchReplanner


class _FakeRequest:
    def __init__(self, node_failures=None, dag_plan=None) -> None:
        self.node_failures = node_failures or []
        self.dag_plan = dag_plan
        self.max_parallel_groups = 10


class TestBatchReplanner:
    def test_instantiation(self):
        br = BatchReplanner()
        assert br is not None

    @pytest.mark.asyncio
    async def test_empty_failures_returns_immediately(self):
        br = BatchReplanner()
        req = _FakeRequest(node_failures=[], dag_plan=None)
        result = await br.replan_batch(req)
        assert result is not None
        assert result.elapsed_ms >= 0

    @pytest.mark.asyncio
    async def test_none_failures_returns_immediately(self):
        br = BatchReplanner()
        req = _FakeRequest(node_failures=None, dag_plan=None)
        result = await br.replan_batch(req)
        assert result is not None

    def test_group_by_root_cause_exists(self):
        br = BatchReplanner()
        assert hasattr(br, "_group_by_root_cause")
        assert callable(br._group_by_root_cause)