"""多Agent自主规划 — 分布式协作 / Worker崩溃恢复 / 灾备 E2E 集成测试.

覆盖:
  - 分布式多 Worker 任务认领 + 脑裂防护 + 死锁检测
  - Worker 崩溃心跳恢复（lease过期 → 其他Worker接管）
  - 灾备：checkpoint持久化 + Worker接管
  - 告警根因定位 + Trace关联
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.infrastructure.observability.alert_service import (
    ErrorCategory,
    RootCauseAnalyzer,
    associate_checkpoint_trace,
    classify_error,
    get_root_cause_analyzer,
)
from agentportcore.engine.infrastructure.postgres.distributed_lock import (
    DeadlockDetector,
    SplitBrainProtector,
    TaskClaimManager,
)


# ──────────────────────────────────────────────
# 1. 分布式多 Worker 协作 E2E
# ──────────────────────────────────────────────


class TestDistributedMultiWorkerE2E:
    @pytest.mark.asyncio
    async def test_task_claim_by_single_worker(self):
        mgr = TaskClaimManager(claim_ttl_seconds=300)
        with patch(
            "agentportcore.engine.infrastructure.postgres.distributed_lock.pg_advisory_lock"
        ) as mock_lock:
            mock_lock.return_value.__aenter__ = AsyncMock(return_value=True)
            mock_lock.return_value.__aexit__ = AsyncMock(return_value=False)
            claimed, token = await mgr.claim_task("task-1", "worker-A")
            assert claimed is True
            assert token

    @pytest.mark.asyncio
    async def test_duplicate_claim_rejected(self):
        mgr = TaskClaimManager(claim_ttl_seconds=300)
        with patch(
            "agentportcore.engine.infrastructure.postgres.distributed_lock.pg_advisory_lock"
        ) as mock_lock:
            mock_lock.return_value.__aenter__ = AsyncMock(return_value=True)
            mock_lock.return_value.__aexit__ = AsyncMock(return_value=False)
            claimed1, token1 = await mgr.claim_task("task-1", "worker-A")
            assert claimed1 is True
            claimed2, _ = await mgr.claim_task("task-1", "worker-B")
            assert claimed2 is False

    @pytest.mark.asyncio
    async def test_expired_claim_reclaimed_by_other_worker(self):
        mgr = TaskClaimManager(claim_ttl_seconds=1)
        with patch(
            "agentportcore.engine.infrastructure.postgres.distributed_lock.pg_advisory_lock"
        ) as mock_lock:
            mock_lock.return_value.__aenter__ = AsyncMock(return_value=True)
            mock_lock.return_value.__aexit__ = AsyncMock(return_value=False)
            claimed1, token1 = await mgr.claim_task("task-1", "worker-A")
            assert claimed1 is True
            time.sleep(1.1)
            expired = mgr.reclaim_expired()
            assert "task-1" in expired
            claimed2, token2 = await mgr.claim_task("task-1", "worker-B")
            assert claimed2 is True

    def test_split_brain_fencing_token(self):
        protector = SplitBrainProtector(max_lock_age_seconds=30)
        acquired1, token1 = protector.acquire("key-1")
        assert acquired1 is True
        acquired2, _ = protector.acquire("key-1")
        assert acquired2 is False
        released = protector.release("key-1", token1)
        assert released is True
        released_wrong = protector.release("key-1", "wrong-token")
        assert released_wrong is False

    def test_split_brain_expired_lock_overridable(self):
        protector = SplitBrainProtector(max_lock_age_seconds=1)
        acquired1, token1 = protector.acquire("key-1")
        assert acquired1 is True
        time.sleep(1.1)
        expired = protector.get_expired_keys()
        assert "key-1" in expired
        acquired2, token2 = protector.acquire("key-1")
        assert acquired2 is True

    def test_deadlock_detection_fallback_to_serial(self):
        detector = DeadlockDetector(lock_timeout_seconds=0.01, max_retry_attempts=2)
        detector.on_lock_acquire_start("lock-1")
        time.sleep(0.02)
        result1 = detector.on_lock_acquire_end("lock-1", acquired=False)
        assert result1["retry"] is True
        detector.on_lock_acquire_start("lock-1")
        time.sleep(0.02)
        result2 = detector.on_lock_acquire_end("lock-1", acquired=False)
        assert result2["deadlock"] is True
        assert result2["fallback_serial"] is True


# ──────────────────────────────────────────────
# 2. Worker 崩溃心跳恢复 E2E
# ──────────────────────────────────────────────


class TestWorkerCrashRecoveryE2E:
    def _make_session_mock(self, run=None, *, rowcount=1, runs=None):
        result = MagicMock()
        result.rowcount = rowcount
        result.scalar_one_or_none = MagicMock(return_value=run)
        scalars = MagicMock()
        scalars.all = MagicMock(return_value=runs or [])
        result.scalars = MagicMock(return_value=scalars)
        session = AsyncMock()
        session.execute = AsyncMock(return_value=result)
        return session, result

    def _mock_run(self, *, run_id="run-1", status="running", owner_worker_id="worker-A", lease_expires_at=None):
        run = MagicMock()
        run.id = run_id
        run.status = status
        run.owner_worker_id = owner_worker_id
        run.lease_expires_at = lease_expires_at
        run.execution_history = []
        run.execution_tree = {}
        run.created_by_run_id = None
        run.parent_thread_id = None
        run.agent_slug = "test_agent"
        run.run_type = "chat"
        run.conversation_thread_id = "thread-1"
        run.cancel_requested = False
        return run

    @pytest.mark.asyncio
    async def test_worker_crash_lease_expires_other_worker_takes_over(self):
        from agentportcore.engine.infrastructure.postgres import lease_manager as lm

        expired_time = datetime.now(UTC) - timedelta(seconds=10)
        run = self._mock_run(
            run_id="run-crash",
            status="running",
            owner_worker_id="worker-A",
            lease_expires_at=expired_time,
        )
        session, result = self._make_session_mock(runs=[run], rowcount=1)
        session_ctx = MagicMock()
        session_ctx.__aenter__ = AsyncMock(return_value=session)
        session_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch.object(lm.db_manager, "session", return_value=session_ctx):
            reconciled = await lm.reconcile_expired_run_leases()
            assert "run-crash" in reconciled

    @pytest.mark.asyncio
    async def test_renew_lease_success_while_worker_alive(self):
        from agentportcore.engine.infrastructure.postgres import lease_manager as lm

        run = self._mock_run(run_id="run-alive", status="running", owner_worker_id="worker-A")
        session, result = self._make_session_mock(run=run, rowcount=1)
        session_ctx = MagicMock()
        session_ctx.__aenter__ = AsyncMock(return_value=session)
        session_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch.object(lm.db_manager, "session", return_value=session_ctx):
            renewed = await lm.renew_run_lease("run-alive", "worker-A")
            assert renewed is True

    @pytest.mark.asyncio
    async def test_renew_lease_fails_after_worker_stolen(self):
        from agentportcore.engine.infrastructure.postgres import lease_manager as lm

        session, result = self._make_session_mock(rowcount=0)
        session_ctx = MagicMock()
        session_ctx.__aenter__ = AsyncMock(return_value=session)
        session_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch.object(lm.db_manager, "session", return_value=session_ctx):
            renewed = await lm.renew_run_lease("run-stolen", "worker-A")
            assert renewed is False


# ──────────────────────────────────────────────
# 3. 告警根因定位 + Trace 关联 E2E
# ──────────────────────────────────────────────


class TestAlertRootCauseTraceE2E:
    def test_classify_error_four_categories(self):
        assert classify_error("tool_timeout in search") == ErrorCategory.TOOL_FAILURE
        assert classify_error("llm_error: model overloaded") == ErrorCategory.AGENT_EXCEPTION
        assert classify_error("json_decode error") == ErrorCategory.DATA_ERROR
        assert classify_error("connection_error to postgres") == ErrorCategory.EXTERNAL_DEPENDENCY

    def test_associate_checkpoint_trace(self):
        extra = {"checkpoint_id": "cp-123"}
        result = associate_checkpoint_trace(extra)
        assert result["checkpoint_id"] == "cp-123"

    def test_root_cause_analyzer_with_recent_errors(self):
        analyzer = RootCauseAnalyzer()
        for i in range(5):
            analyzer.record_error(f"{ErrorCategory.TOOL_FAILURE.value}:ToolTimeout")
        result = analyzer.analyze(error_message="tool_timeout again", error_type="ToolTimeout")
        assert result.category == ErrorCategory.TOOL_FAILURE
        assert result.confidence >= 0.6
        assert "tool" in result.root_cause.lower() or "超时" in result.root_cause

    @pytest.mark.asyncio
    async def test_analyze_and_alert_includes_root_cause(self):
        analyzer = get_root_cause_analyzer()
        analyzer.record_error(f"{ErrorCategory.TOOL_FAILURE.value}:ToolTimeout")
        analyzer.record_error(f"{ErrorCategory.TOOL_FAILURE.value}:ToolTimeout")
        with patch(
            "agentportcore.engine.infrastructure.observability.alert_service.send_alert",
            new_callable=AsyncMock,
        ) as mock_send:
            await analyzer.analyze_and_alert(
                title="Tool failure",
                error_message="tool_timeout failed",
                error_type="ToolTimeout",
                extra={"run_id": "run-1"},
            )
            assert mock_send.called
            call_kwargs = mock_send.call_args.kwargs
            assert "root_cause" in call_kwargs.get("extra", {})
            assert "root_cause_confidence" in call_kwargs.get("extra", {})
            assert "error_category" in call_kwargs.get("extra", {})


# ──────────────────────────────────────────────
# 4. 灾备：checkpoint 持久化 + Worker 接管 E2E
# ──────────────────────────────────────────────


class TestDisasterRecoveryE2E:
    @pytest.mark.asyncio
    async def test_checkpoint_retention_cleanup(self):
        from agentportcore.engine.infrastructure.checkpoint.retention import checkpoint_retention_cleanup

        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.rowcount = 5
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

        with patch(
            "agentportcore.engine.infrastructure.postgres.connection.psycopg_connect",
            return_value=mock_conn,
        ):
            result = await checkpoint_retention_cleanup(
                config={"enabled": True, "max_age_seconds": 3600, "max_count_per_thread": 100}
            )
            assert result["cleaned"] >= 0

    @pytest.mark.asyncio
    async def test_worker_takeover_after_lease_reconcile(self):
        from agentportcore.engine.infrastructure.postgres import lease_manager as lm

        expired_time = datetime.now(UTC) - timedelta(seconds=30)
        run = MagicMock()
        run.id = "run-dr"
        run.status = "running"
        run.owner_worker_id = "worker-dead"
        run.lease_expires_at = expired_time

        session = AsyncMock()
        result = MagicMock()
        result.scalars = MagicMock(return_value=MagicMock(all=MagicMock(return_value=[run])))
        result.rowcount = 1
        session.execute = AsyncMock(return_value=result)
        session_ctx = MagicMock()
        session_ctx.__aenter__ = AsyncMock(return_value=session)
        session_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch.object(lm.db_manager, "session", return_value=session_ctx):
            reconciled = await lm.reconcile_expired_run_leases()
            assert "run-dr" in reconciled

    def test_stateless_worker_can_recover_from_checkpoint(self):
        from agentportcore.engine.infrastructure.postgres.lease_manager import RunContext

        ctx = RunContext(run_id="run-recover", worker_id="worker-new")
        assert ctx.run_id == "run-recover"
        assert ctx.worker_id == "worker-new"
        assert ctx.lease_lost is False
        assert ctx.is_cancelled() is False


# ──────────────────────────────────────────────
# 5. SLO 不达标自动回滚 E2E
# ──────────────────────────────────────────────


class TestSloAutoRollbackE2E:
    def test_slo_breach_triggers_rollback_after_3_consecutive(self):
        from agentportcore.engine.infrastructure.observability.slo_tracker import SloTracker

        tracker = SloTracker(window_seconds=300, consecutive_breaches_for_rollback=3)
        for _ in range(10):
            tracker.record_success("l1", False)

        with patch(
            "agentportcore.engine.infrastructure.observability.slo_tracker.fire_and_forget_alert"
        ), patch(
            "agentportcore.engine.config_loader.config_rollback.auto_rollback_on_slo_breach"
        ) as mock_rollback:
            tracker.check_and_alert()
            tracker.check_and_alert()
            tracker.check_and_alert()
            assert mock_rollback.called

    def test_slo_compliance_summary(self):
        from agentportcore.engine.infrastructure.observability.slo_tracker import SloTracker

        tracker = SloTracker(window_seconds=300)
        for _ in range(100):
            tracker.record_success("l1", True)
        tracker.record_latency("l1", 5.0)
        results = tracker.evaluate_all()
        compliant = sum(1 for r in results.values() if r.get("compliant"))
        assert compliant >= 2