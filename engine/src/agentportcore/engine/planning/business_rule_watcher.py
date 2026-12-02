"""业务规则变更动态适配 (实施方案 environment_adaptation.business_rule_change_adaptation).

机制:
  - PG 配置 + LISTEN/NOTIFY 广播 (已有 ConfigDomainLoader)
  - replan_on_rule_change: 规则版本变化时标记受影响任务需重规划
  - 30s 版本校验: 定期检查 business_rule_version, 不一致触发重规划
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from loguru import logger


class BusinessRuleWatcher:
    """业务规则变更监听器 — replan_on_rule_change.

    支持两种检测方式:
      1. PG LISTEN/NOTIFY 实时推送（首选，延迟 < 1s）
      2. 30s 轮询兜底（PG 不可用时降级）
    """

    VERSION_CHECK_INTERVAL = 30  # 30s 版本校验
    NOTIFY_CHANNEL = "business_rule_change"

    def __init__(self) -> None:
        self._versions: dict[str, int] = {}
        self._last_check: dict[str, float] = {}
        self._affected_runs: set[str] = set()
        self._listen_task: asyncio.Task | None = None
        self._listening = False

    def register_rule(self, rule_key: str, version: int) -> None:
        self._versions[rule_key] = version
        self._last_check[rule_key] = time.monotonic()

    def check_and_notify(self, rule_key: str, current_version: int) -> tuple[bool, str]:
        """检查规则版本是否变化.

        Returns:
            (changed, message) — changed=True 时应触发重规划
        """
        prev = self._versions.get(rule_key)
        if prev is not None and prev != current_version:
            self._versions[rule_key] = current_version
            logger.warning(
                f"[BusinessRuleWatcher] rule={rule_key} changed v{prev} -> v{current_version}, "
                f"marking affected runs for replan"
            )
            return True, f"rule {rule_key} version changed {prev}->{current_version}"
        self._versions[rule_key] = current_version
        self._last_check[rule_key] = time.monotonic()
        return False, ""

    def mark_run_affected(self, run_id: str) -> None:
        self._affected_runs.add(run_id)

    def is_run_affected(self, run_id: str) -> bool:
        return run_id in self._affected_runs

    def clear_run(self, run_id: str) -> None:
        self._affected_runs.discard(run_id)

    def get_stale_rules(self) -> list[str]:
        """返回超过 30s 未校验的规则."""
        now = time.monotonic()
        return [
            k for k, ts in self._last_check.items()
            if now - ts >= self.VERSION_CHECK_INTERVAL
        ]

    async def start_listen(self) -> bool:
        """启动 PG LISTEN/NOTIFY 异步监听.

        建立独立 PG 连接执行 LISTEN business_rule_change，
        后台协程持续消费 NOTIFY 消息并更新本地版本缓存。

        Returns:
            True 表示监听已启动，False 表示降级为轮询模式
        """
        if self._listening:
            return True

        try:
            from agentportcore.engine.config.settings import get_settings
            db_url = get_settings().database_url or ""
            if not db_url.startswith("postgresql"):
                logger.warning("[BusinessRuleWatcher] no postgres db_url, fallback to polling")
                return False

            clean_url = db_url.replace("postgresql+asyncpg://", "postgresql://")
            clean_url = clean_url.replace("postgresql+psycopg://", "postgresql://")

            from psycopg import AsyncConnection

            self._listen_task = asyncio.create_task(
                self._listen_loop(clean_url)
            )
            self._listening = True
            logger.info(f"[BusinessRuleWatcher] PG LISTEN started on channel={self.NOTIFY_CHANNEL}")
            return True
        except Exception as exc:
            logger.warning(f"[BusinessRuleWatcher] start_listen failed, fallback to polling: {exc}")
            self._listening = False
            return False

    async def _listen_loop(self, conninfo: str) -> None:
        """后台监听循环 — 消费 NOTIFY 消息."""
        while True:
            conn = None
            try:
                from psycopg import AsyncConnection
                conn = await AsyncConnection.connect(conninfo, autocommit=True)
                await conn.execute(f"LISTEN {self.NOTIFY_CHANNEL}")
                logger.info("[BusinessRuleWatcher] LISTEN channel ready, waiting for NOTIFY...")

                while True:
                    notify = await conn.notifies.get()
                    try:
                        payload = json.loads(notify.payload)
                        rule_key = payload.get("rule_key")
                        version = payload.get("version")
                        if rule_key is not None and version is not None:
                            changed, msg = self.check_and_notify(rule_key, int(version))
                            if changed:
                                logger.info(
                                    f"[BusinessRuleWatcher] NOTIFY received: {msg} "
                                    f"(affected_runs={len(self._affected_runs)})"
                                )
                    except Exception as _exc:
                        logger.debug(f"[BusinessRuleWatcher] notify payload parse failed: {_exc}")
            except asyncio.CancelledError:
                logger.info("[BusinessRuleWatcher] listen loop cancelled")
                break
            except Exception as exc:
                logger.warning(f"[BusinessRuleWatcher] listen connection error, reconnect in 5s: {exc}")
                await asyncio.sleep(5)
            finally:
                if conn is not None:
                    try:
                        await conn.close()
                    except Exception:
                        pass

    async def stop_listen(self) -> None:
        """停止 PG LISTEN/NOTIFY 监听."""
        if self._listen_task is not None:
            self._listen_task.cancel()
            try:
                await self._listen_task
            except (asyncio.CancelledError, Exception):
                pass
            self._listen_task = None
        self._listening = False
        logger.info("[BusinessRuleWatcher] PG LISTEN stopped")

    @property
    def is_listening(self) -> bool:
        return self._listening


_watcher_instance: BusinessRuleWatcher | None = None


def get_business_rule_watcher() -> BusinessRuleWatcher:
    global _watcher_instance
    if _watcher_instance is None:
        _watcher_instance = BusinessRuleWatcher()
    return _watcher_instance


__all__ = ["BusinessRuleWatcher", "get_business_rule_watcher"]
