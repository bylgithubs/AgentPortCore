"""LangGraph StateGraph Wave 并行执行的写冲突 Reducer 接口。

当 Kahn Wave 内多个 Agent 并行写同一个 state field 时，
Reducer 定义如何合并冲突写入。支持三种策略:
  1. last_write_wins — 后写入覆盖前写入 (默认，适合简单标量)
  2. append_list     — 列表追加 (适合 messages / artifacts 累积)
  3. merge_dict      — 字典深度合并 (适合 metadata / results 聚合)
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Optional

ReducerFn = Callable[[Any, Any], Any]


def last_write_wins(existing: Any, new_value: Any) -> Any:
    return new_value


def append_list(existing: list[Any], new_value: list[Any] | Any) -> list[Any]:
    if existing is None:
        existing = []
    if isinstance(new_value, list):
        return existing + new_value
    existing.append(new_value)
    return existing


def merge_dict(existing: dict[str, Any], new_value: dict[str, Any]) -> dict[str, Any]:
    if existing is None:
        existing = {}
    if not isinstance(new_value, dict):
        return new_value
    result = dict(existing)
    for k, v in new_value.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = merge_dict(result[k], v)
        else:
            result[k] = v
    return result


class WaveReducer:
    """Wave 并行写冲突解决器 — 按 field 名配置合并策略。"""

    STRATEGIES: dict[str, ReducerFn] = {
        "last_write_wins": last_write_wins,
        "append_list": append_list,
        "merge_dict": merge_dict,
    }

    def __init__(self, field_strategies: dict[str, str | ReducerFn] | None = None) -> None:
        self._field_reducers: dict[str, ReducerFn] = {}
        if field_strategies:
            for field_name, strategy in field_strategies.items():
                if isinstance(strategy, str):
                    fn = self.STRATEGIES.get(strategy, last_write_wins)
                else:
                    fn = strategy
                self._field_reducers[field_name] = fn

    def register(self, field_name: str, strategy: str | ReducerFn) -> None:
        if isinstance(strategy, str):
            fn = self.STRATEGIES.get(strategy)
            if fn is None:
                raise ValueError(f"Unknown strategy: {strategy}")
        else:
            fn = strategy
        self._field_reducers[field_name] = fn

    def reduce(self, field_name: str, existing: Any, new_value: Any) -> Any:
        reducer = self._field_reducers.get(field_name, last_write_wins)
        return reducer(existing, new_value)


def get_default_wave_reducer() -> WaveReducer:
    """默认 reducer — messages 追加, metadata 合并, 其他 last_write_wins。"""
    return WaveReducer(
        {
            "messages": "append_list",
            "artifacts": "append_list",
            "metadata": "merge_dict",
            "results": "merge_dict",
            "status": "last_write_wins",
            "final_output": "last_write_wins",
        }
    )
