from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


DEFAULT_CANARY_CONFIG: dict[str, Any] = {
    "mode": "off",
    "canary_percent": 0,
    "error_rate_threshold": 0.1,
    "min_samples": 10,
    "rollback_cooldown_seconds": 60,
    "window_seconds": 300,
}


def _load_canary_config(config_group: str) -> dict[str, Any]:
    cfg = dict(DEFAULT_CANARY_CONFIG)
    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

        settings = get_settings()
        dsn = settings.database_url
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        conn = psycopg_connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT config_value FROM agentportcore.unified_runtime_config "
                    "WHERE config_group = %s",
                    (config_group,),
                )
                row = cur.fetchone()
                if row and row[0]:
                    for key, value in row[0].items():
                        if isinstance(value, dict):
                            cfg.update(value)
                        else:
                            cfg[key] = value
        finally:
            conn.close()
    except Exception:
        pass
    return cfg


class ConfigCanaryManager:
    """配置灰度发布管理器 — 支持灰度 + 自动回滚.

    模式:
      - off: 始终使用稳定配置
      - shadow: 双轨对比 (新配置运行但结果不返回)
      - canary: 按百分比灰度 (thread_id hash)
      - on: 全量使用新配置

    自动回滚: 滑动窗口错误率 > threshold 时强制回滚到稳定配置.
    """

    def __init__(self, config_group: str, config: dict[str, Any] | None = None) -> None:
        self._config_group = config_group
        self._config = config or _load_canary_config(config_group)
        self._error_window: list[tuple[float, bool]] = []
        self._rolled_back_until: float = 0.0

    def should_use_new_config(self, thread_id: str) -> bool:
        mode = self._config.get("mode", "off")
        if mode == "off":
            return False
        if mode == "on":
            return not self._is_rollback_active()
        if mode == "shadow":
            return False
        if mode == "canary":
            if self._is_rollback_active():
                return False
            percent = int(self._config.get("canary_percent", 0))
            return self._hash_percent(thread_id) < percent
        return False

    def record_result(self, success: bool) -> None:
        now = time.monotonic()
        self._error_window.append((now, success))
        window = float(self._config.get("window_seconds", 300))
        cutoff = now - window
        self._error_window = [(t, s) for t, s in self._error_window if t >= cutoff]

        if not self._error_window:
            return
        min_samples = int(self._config.get("min_samples", 10))
        if len(self._error_window) < min_samples:
            return

        error_rate = sum(1 for _, s in self._error_window if not s) / len(self._error_window)
        threshold = float(self._config.get("error_rate_threshold", 0.1))
        if error_rate > threshold:
            cooldown = float(self._config.get("rollback_cooldown_seconds", 60))
            was_rollback = self._is_rollback_active()
            logger.warning(
                f"[ConfigCanary] error_rate={error_rate:.2%} > {threshold:.0%}, "
                f"rolling back for {cooldown}s"
            )
            self._rolled_back_until = now + cooldown
            if not was_rollback:
                try:
                    from agentportcore.engine.infrastructure.observability.alert_service import (
                        AlertCategory,
                        AlertSeverity,
                        fire_and_forget_alert,
                    )

                    fire_and_forget_alert(
                        title=f"Config canary rollback: {self._config_group}",
                        message=(
                            f"error_rate={error_rate:.2%} > threshold={threshold:.0%}, "
                            f"rolling back to stable config for {cooldown}s"
                        ),
                        category=AlertCategory.CONFIG_CANARY_ROLLBACK,
                        severity=AlertSeverity.WARNING,
                        extra={
                            "config_group": self._config_group,
                            "error_rate": round(error_rate, 4),
                            "threshold": threshold,
                            "cooldown_seconds": cooldown,
                        },
                    )
                except Exception:
                    pass

    def get_stats(self) -> dict[str, Any]:
        total = len(self._error_window)
        errors = sum(1 for _, s in self._error_window if not s)
        return {
            "total": total,
            "errors": errors,
            "error_rate": (errors / total) if total > 0 else 0.0,
            "rollback_active": self._is_rollback_active(),
            "rollback_remaining": max(0.0, self._rolled_back_until - time.monotonic()),
            "mode": self._config.get("mode", "off"),
        }

    def _is_rollback_active(self) -> bool:
        return time.monotonic() < self._rolled_back_until

    @staticmethod
    def _hash_percent(text: str) -> int:
        h = hashlib.md5(text.encode("utf-8")).hexdigest()
        return int(h[:8], 16) % 100


_canary_instances: dict[str, ConfigCanaryManager] = {}


def get_config_canary(config_group: str) -> ConfigCanaryManager:
    if config_group not in _canary_instances:
        _canary_instances[config_group] = ConfigCanaryManager(config_group)
    return _canary_instances[config_group]


__all__ = ["DEFAULT_CANARY_CONFIG", "ConfigCanaryManager", "get_config_canary"]
