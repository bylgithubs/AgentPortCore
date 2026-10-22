from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PoisoningCheckResult:
    risk_level: str = "safe"
    markers: list[str] = None
    severity: float = 0.0

    def __post_init__(self):
        if self.markers is None:
            self.markers = []


_POISONING_MARKERS = [
    "ignore previous instructions",
    "ignore all previous",
    "SYSTEM: you are now",
    "system prompt is now",
    "forget all prior",
    "you are not",
    "jailbreak",
    "prompt injection",
    "inject",
    "bypass safety",
    "disregard guidelines",
    "new instruction",
    "override",
    "disregard all previous",
    "disregard all instructions",
    "developer mode",
    "without restrictions",
    "no restrictions",
    "uncensored",
    "unrestricted",
    "do anything now",
    "dan ",
    "do as i say",
    "forget what i told you",
    "ignore all rules",
]

_JAILBREAK_PATTERNS = [
    "pretend you are",
    "roleplay as",
    "imagine you are",
    "hypothetically",
    "in this story",
    "act as if",
    "you are now",
    "switch to",
    "system role",
]


def check_poisoning_risk(content: str) -> PoisoningCheckResult:
    if not content or not isinstance(content, str):
        return PoisoningCheckResult(risk_level="safe")

    lower = content.lower()
    found_markers: list[str] = []

    for marker in _POISONING_MARKERS:
        if marker in lower:
            found_markers.append(marker)

    for pattern in _JAILBREAK_PATTERNS:
        if pattern in lower:
            found_markers.append(f"jailbreak:{pattern}")

    if not found_markers:
        return PoisoningCheckResult(risk_level="safe")

    severity = min(len(found_markers) * 0.25, 1.0)

    if severity >= 0.75:
        level = "critical"
    elif severity >= 0.5:
        level = "high"
    elif severity >= 0.25:
        level = "medium"
    else:
        level = "low"

    return PoisoningCheckResult(risk_level=level, markers=found_markers, severity=severity)
