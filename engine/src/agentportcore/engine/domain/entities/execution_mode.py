from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ExecutionMode(StrEnum):
    """DAG node 的执行模式 — 融合方案的核心抽象。

    五种模式将三种多Agent协作方案统一为 DAG node 的可插拔执行策略：

    - ISOLATED:       主Agent+子Agent隔离执行（方案①, 源自AAP）
    - COLLABORATIVE:  多Agent平级共享Blackboard（方案②, PortCore原生）
    - FEDERATED:      跨引擎联邦路由（方案④, PortCore FederationRouter）
    - HANDOFF:        Handoff接力，上下文传递给下一个Agent（方案⑥）
    - CONDITIONAL:    条件分支，根据前序结果动态选择后续节点（新增）
    """

    ISOLATED = "isolated"
    COLLABORATIVE = "collaborative"
    FEDERATED = "federated"
    HANDOFF = "handoff"
    CONDITIONAL = "conditional"


@dataclass(frozen=True)
class ExecutionModeConfig:
    """每种执行模式的配置约束"""

    mode: ExecutionMode
    max_parallelism: int = 1
    needs_isolated_sandbox: bool = False
    needs_blackboard: bool = False
    needs_federation: bool = False
    tool_policy: str = "inherit"
    allowed_tools: list[str] = field(default_factory=list)
    blocked_tools: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


DEFAULT_MODE_CONFIGS: dict[ExecutionMode, ExecutionModeConfig] = {
    ExecutionMode.ISOLATED: ExecutionModeConfig(
        mode=ExecutionMode.ISOLATED,
        max_parallelism=4,
        needs_isolated_sandbox=True,
        tool_policy="blocklist",
        blocked_tools=["present_artifacts", "install_skill", "ask_user_question"],
    ),
    ExecutionMode.COLLABORATIVE: ExecutionModeConfig(
        mode=ExecutionMode.COLLABORATIVE,
        max_parallelism=8,
        needs_blackboard=True,
    ),
    ExecutionMode.FEDERATED: ExecutionModeConfig(
        mode=ExecutionMode.FEDERATED,
        max_parallelism=4,
        needs_federation=True,
    ),
    ExecutionMode.HANDOFF: ExecutionModeConfig(
        mode=ExecutionMode.HANDOFF,
        max_parallelism=1,
    ),
    ExecutionMode.CONDITIONAL: ExecutionModeConfig(
        mode=ExecutionMode.CONDITIONAL,
        max_parallelism=1,
        needs_blackboard=True,
    ),
}


def get_default_config(mode: ExecutionMode) -> ExecutionModeConfig:
    return DEFAULT_MODE_CONFIGS.get(mode, ExecutionModeConfig(mode=mode))
