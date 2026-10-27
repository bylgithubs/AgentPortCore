from __future__ import annotations


class ExecModeCombinationError(Exception):
    """ExecutionMode 组合/互斥校验失败."""


class ExecutionModeValidator:
    """校验 AgentManifest.supported_execution_modes 的合法性.

    规则:
    - isolated ↔ federated 互斥 (无法既是隔离子 Agent 又参与联邦)
    - conditional 必须配合至少一个 base 模式 (collaborative / isolated)
    - handoff 不允许与 isolated 同时出现 (隔离子 Agent 不负责 handoff)
    - collaborative 与 federated 不允许同时出现 (同一个节点既平级又联邦)
    """

    _EXCLUSIVE_PAIRS: set[tuple[str, str]] = {
        ("isolated", "federated"),
        ("isolated", "handoff"),
        ("collaborative", "federated"),
    }

    _CONTEXT_REQUIREMENTS: dict[str, set[str]] = {
        "conditional": {"collaborative", "isolated"},
    }

    def validate(self, modes: list[str]) -> None:
        seen = set(modes)
        for a, b in self._EXCLUSIVE_PAIRS:
            if a in seen and b in seen:
                raise ExecModeCombinationError(
                    f"execution modes '{a}' and '{b}' are mutually exclusive"
                )
        for required, must_have in self._CONTEXT_REQUIREMENTS.items():
            if required in seen and not (seen & must_have):
                raise ExecModeCombinationError(
                    f"'{required}' mode requires at least one of {sorted(must_have)}"
                )

    def validate_handoff(self, modes: list[str], has_predecessor: bool) -> None:
        """运行时校验: handoff 模式必须有前驱节点 (否则无 handoff 来源)."""
        self.validate(modes)
        if "handoff" in modes and not has_predecessor:
            raise ExecModeCombinationError(
                "handoff mode requires at least one predecessor node in the DAG"
            )

    def is_valid(self, modes: list[str]) -> bool:
        try:
            self.validate(modes)
            return True
        except ExecModeCombinationError:
            return False
