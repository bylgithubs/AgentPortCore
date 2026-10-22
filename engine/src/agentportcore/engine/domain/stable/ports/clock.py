"""Clock Adapter — 时间源抽象，用于 Quota 多维度配额的可注入时间。

生产环境可用 NTP/PTP 时间源，测试环境可注入固定时间做边界测试。
"""

from __future__ import annotations

import time as _time
from collections.abc import Callable
from typing import Protocol, runtime_checkable


@runtime_checkable
class ClockPort(Protocol):
    def now(self) -> float: ...


class SystemClock:
    """默认系统时钟 — time.time()."""

    def now(self) -> float:
        return _time.time()


class FakeClock:
    """可注入时间的测试时钟。"""

    def __init__(self, initial: float = 1.7e9) -> None:
        self._t = initial

    def now(self) -> float:
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds

    def set(self, t: float) -> None:
        self._t = t


def make_system_clock() -> ClockPort:
    return SystemClock()
