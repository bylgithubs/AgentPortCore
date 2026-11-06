from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from loguru import logger


async def snapshot_config(
    *, config_group: str, config_key: str, reason: str | None = None, created_by: str = "system"
) -> str:
    """将当前 unified_runtime_config 配置写入 config_snapshot 快照表.

    变更前调用, 用于支持版本回滚（方案 10.8）.
    返回 snapshot_id.
    """
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from sqlalchemy import text

    snapshot_id = uuid.uuid4().hex
    async with db_manager.session() as db:
        result = await db.execute(text(
            "SELECT config_value, version FROM agentportcore.unified_runtime_config "
            "WHERE config_group = :g AND config_key = :k"
        ), {"g": config_group, "k": config_key})
        row = result.fetchone()
        if not row:
            logger.debug(f"[config_snapshot] no current config for {config_group}.{config_key}")
            return snapshot_id

        config_value = row[0]
        version = row[1] or 1
        if isinstance(config_value, str):
            config_value = json.loads(config_value)

        await db.execute(text(
            "INSERT INTO agentportcore.config_snapshot "
            "(snapshot_id, config_group, config_key, config_value, version, reason, created_by) "
            "VALUES (:sid, :g, :k, cast(:v as jsonb), :ver, :reason, :by)"
        ), {
            "sid": snapshot_id,
            "g": config_group,
            "k": config_key,
            "v": json.dumps(config_value, default=str),
            "ver": version,
            "reason": reason,
            "by": created_by,
        })
        await db.commit()

    logger.info(f"[config_snapshot] saved {config_group}.{config_key} -> {snapshot_id}")
    return snapshot_id


async def rollback_to_snapshot(snapshot_id: str) -> bool:
    """按 snapshot_id 恢复 unified_runtime_config 到快照状态.

    返回 True 表示回滚成功.
    """
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from sqlalchemy import text

    async with db_manager.session() as db:
        result = await db.execute(text(
            "SELECT config_group, config_key, config_value, version "
            "FROM agentportcore.config_snapshot WHERE snapshot_id = :sid"
        ), {"sid": snapshot_id})
        row = result.fetchone()
        if not row:
            logger.warning(f"[config_rollback] snapshot not found: {snapshot_id}")
            return False

        config_group, config_key, config_value, version = row
        if isinstance(config_value, str):
            config_value = json.loads(config_value)

        await db.execute(text(
            "UPDATE agentportcore.unified_runtime_config "
            "SET config_value = cast(:v as jsonb), version = :ver, updated_at = NOW() "
            "WHERE config_group = :g AND config_key = :k"
        ), {
            "v": json.dumps(config_value, default=str),
            "ver": (version or 1) + 1,
            "g": config_group,
            "k": config_key,
        })
        await db.commit()

    logger.info(f"[config_rollback] restored {config_group}.{config_key} from snapshot {snapshot_id}")
    return True


async def get_latest_snapshot(config_group: str, config_key: str) -> dict[str, Any] | None:
    """获取指定配置项最近一次快照."""
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from sqlalchemy import text

    async with db_manager.session() as db:
        result = await db.execute(text(
            "SELECT snapshot_id, config_value, version, reason, created_at "
            "FROM agentportcore.config_snapshot "
            "WHERE config_group = :g AND config_key = :k "
            "ORDER BY created_at DESC LIMIT 1"
        ), {"g": config_group, "k": config_key})
        row = result.fetchone()

    if not row:
        return None
    return {
        "snapshot_id": row[0],
        "config_value": row[1],
        "version": row[2],
        "reason": row[3],
        "created_at": row[4].isoformat() if isinstance(row[4], datetime) else row[4],
    }


async def auto_rollback_on_slo_breach(
    config_group: str, config_key: str, *, consecutive_breaches: int = 3
) -> bool:
    """SLO 不达标连续超阈值时自动回滚到上一配置快照（方案 10.7/10.8）.

    consecutive_breaches: 连续 SLO 不达标次数，达到则触发回滚.
    """
    latest = await get_latest_snapshot(config_group, config_key)
    if not latest:
        logger.debug(f"[config_rollback] no snapshot available for {config_group}.{config_key}")
        return False

    from agentportcore.engine.infrastructure.observability.alert_service import (
        AlertCategory,
        AlertSeverity,
        fire_and_forget_alert,
    )

    fire_and_forget_alert(
        title="Config auto-rollback triggered",
        message=f"SLO breach ({consecutive_breaches}x), rolling back {config_group}.{config_key}",
        category=AlertCategory.SLO_BREACH,
        severity=AlertSeverity.CRITICAL,
        extra={"snapshot_id": latest["snapshot_id"]},
    )

    return await rollback_to_snapshot(latest["snapshot_id"])