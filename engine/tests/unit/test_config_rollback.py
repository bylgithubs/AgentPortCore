from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.config_loader.config_rollback import (
    auto_rollback_on_slo_breach,
    get_latest_snapshot,
    rollback_to_snapshot,
    snapshot_config,
)


class TestSnapshotConfig:
    @pytest.mark.asyncio
    async def test_snapshot_creates_record(self):
        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.fetchone.return_value = ({"key": "value"}, 2)
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_ctx = MagicMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_session)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch(
            "agentportcore.engine.infrastructure.postgres.database.db_manager.session",
            return_value=mock_ctx,
        ):
            sid = await snapshot_config(
                config_group="g", config_key="k", reason="test", created_by="u1"
            )
            assert sid
            assert mock_session.execute.call_count == 2

    @pytest.mark.asyncio
    async def test_snapshot_no_current_config(self):
        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.fetchone.return_value = None
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_ctx = MagicMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_session)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch(
            "agentportcore.engine.infrastructure.postgres.database.db_manager.session",
            return_value=mock_ctx,
        ):
            sid = await snapshot_config(config_group="g", config_key="k")
            assert sid
            assert mock_session.execute.call_count == 1


class TestRollbackToSnapshot:
    @pytest.mark.asyncio
    async def test_rollback_success(self):
        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.fetchone.return_value = ("g", "k", {"key": "old"}, 1)
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_ctx = MagicMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_session)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch(
            "agentportcore.engine.infrastructure.postgres.database.db_manager.session",
            return_value=mock_ctx,
        ):
            ok = await rollback_to_snapshot("snap-123")
            assert ok is True
            assert mock_session.execute.call_count == 2

    @pytest.mark.asyncio
    async def test_rollback_snapshot_not_found(self):
        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.fetchone.return_value = None
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_ctx = MagicMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_session)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch(
            "agentportcore.engine.infrastructure.postgres.database.db_manager.session",
            return_value=mock_ctx,
        ):
            ok = await rollback_to_snapshot("nonexistent")
            assert ok is False


class TestGetLatestSnapshot:
    @pytest.mark.asyncio
    async def test_get_latest_returns_dict(self):
        mock_session = AsyncMock()
        mock_result = MagicMock()
        now = datetime.now(UTC)
        mock_result.fetchone.return_value = ("snap-1", {"k": "v"}, 1, "reason", now)
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_ctx = MagicMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_session)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch(
            "agentportcore.engine.infrastructure.postgres.database.db_manager.session",
            return_value=mock_ctx,
        ):
            result = await get_latest_snapshot("g", "k")
            assert result is not None
            assert result["snapshot_id"] == "snap-1"
            assert result["version"] == 1
            assert result["reason"] == "reason"

    @pytest.mark.asyncio
    async def test_get_latest_none_when_no_snapshot(self):
        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.fetchone.return_value = None
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_ctx = MagicMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_session)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch(
            "agentportcore.engine.infrastructure.postgres.database.db_manager.session",
            return_value=mock_ctx,
        ):
            result = await get_latest_snapshot("g", "k")
            assert result is None


class TestAutoRollbackOnSloBreach:
    @pytest.mark.asyncio
    async def test_auto_rollback_no_snapshot(self):
        with patch(
            "agentportcore.engine.config_loader.config_rollback.get_latest_snapshot",
            return_value=None,
        ):
            ok = await auto_rollback_on_slo_breach("g", "k", consecutive_breaches=3)
            assert ok is False

    @pytest.mark.asyncio
    async def test_auto_rollback_triggers_rollback(self):
        with patch(
            "agentportcore.engine.config_loader.config_rollback.get_latest_snapshot",
            return_value={"snapshot_id": "snap-1"},
        ), patch(
            "agentportcore.engine.config_loader.config_rollback.rollback_to_snapshot",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_rollback, patch(
            "agentportcore.engine.infrastructure.observability.alert_service.fire_and_forget_alert"
        ) as mock_alert:
            ok = await auto_rollback_on_slo_breach("g", "k", consecutive_breaches=3)
            assert ok is True
            mock_rollback.assert_called_once_with("snap-1")
            assert mock_alert.called