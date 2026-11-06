"""业务规则变更动态适配 (实施方案 environment_adaptation.business_rule_change_adaptation).

机制:
  - PG 配置 + LISTEN/NOTIFY 广播 (已有 ConfigDomainLoader)
  - replan_on_rule_change: 规则版本变化时标记受影响任务需重规划
  - 30s 版本校验: 定期检查 business_rule_version, 不一致触发重规划
"""
from __future__ import annotations

import time
from typing import Any

from loguru import logger


class BusinessRuleWatcher:
    """业务规则变更监听器 — replan_on_rule_change."""

    VERSION_CHECK_INTERVAL = 30  # 30s 版本校验

    def __init__(self) -> None:
        self._versions: dict[str, int] = {}
        self._last_check: dict[str, float] = {}
        self._affected_runs: set[str] = set()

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


_watcher_instance: BusinessRuleWatcher | None = None


def get_business_rule_watcher() -> BusinessRuleWatcher:
    global _watcher_instance
    if _watcher_instance is None:
        _watcher_instance = BusinessRuleWatcher()
    return _watcher_instance


__all__ = ["BusinessRuleWatcher", "get_business_rule_watcher"]