from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class ExecutionBudget:
    """DAG 执行资源预算"""

    max_total_tokens: int = 100_000
    max_duration_seconds: int = 600
    max_parallel_nodes: int = 4
    per_node_timeout_seconds: int = 120


@dataclass
class NodeResult:
    node_id: str
    success: bool
    output: str = ""
    error: str | None = None
    latency_ms: float = 0.0
    token_usage: int = 0


@dataclass
class DagExecutionResult:
    results: dict[str, NodeResult] = field(default_factory=dict)
    total_waves: int = 0
    completed_nodes: int = 0
    failed_nodes: int = 0
    skipped_nodes: int = 0
    total_latency_ms: float = 0.0
    verify_passed: bool | None = None

