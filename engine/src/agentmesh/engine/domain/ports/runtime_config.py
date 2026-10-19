from __future__ import annotations

from typing import Protocol


class RuntimeConfigPort(Protocol):
    @property
    def verifier_enabled(self) -> bool: ...
    @property
    def verifier_mode(self) -> str: ...
    @property
    def verifier_max_sandbox_timeout_seconds(self) -> int: ...

    @property
    def collaboration_max_collaborators(self) -> int: ...
    @property
    def collaboration_max_debate_rounds(self) -> int: ...
    @property
    def collaboration_consensus_threshold(self) -> float: ...
    @property
    def collaboration_min_for_consensus(self) -> int: ...

    @property
    def eval_l1_enabled(self) -> bool: ...
    @property
    def eval_l2_enabled(self) -> bool: ...
    @property
    def eval_aggregate_weight_l1(self) -> float: ...
    @property
    def eval_aggregate_weight_l2(self) -> float: ...
    @property
    def eval_aggregate_weight_l3(self) -> float: ...

    @property
    def agent_market_enabled(self) -> bool: ...
    @property
    def agent_market_flush_interval_seconds(self) -> int: ...


_provider: RuntimeConfigPort | None = None


def get_runtime_config() -> RuntimeConfigPort:
    if _provider is None:
        raise RuntimeError("RuntimeConfigPort not initialized — call set_runtime_config() from application layer first")
    return _provider


def set_runtime_config(provider: RuntimeConfigPort) -> None:
    global _provider
    _provider = provider
