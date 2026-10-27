from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class LocalSandboxConfig:
    workspace_base_dir: Path | str | None = None
    max_commands_per_session: int = 100
    command_timeout: float = 30.0
    blocked_patterns: list[str] = field(
        default_factory=lambda: [
            "sudo ",
            "curl.*\\|.*bash",
            "wget.*\\|.*bash",
            "rm -rf /",
            "mkfs",
            ":(){ :|:& };:",
            "> /dev/sda",
            "dd if=/dev",
        ]
    )
    allow_network: bool = False

    def __post_init__(self) -> None:
        if self.workspace_base_dir is None:
            self.workspace_base_dir = Path("/tmp/agentportcore-sandbox")
        if isinstance(self.workspace_base_dir, str):
            self.workspace_base_dir = Path(self.workspace_base_dir)
