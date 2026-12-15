"""L3 故障注入评测判定器。

对每个故障注入样本，验证其故障类型受支持、期望恢复策略命中该故障类型的
标准恢复关键词，即视为场景定义有效且通过。确定性，零 LLM、零外部依赖。

真正的运行时故障注入（挂起进程/断网等）属于 e2e 范畴，不在评测集层执行；
本判定器保证"故障场景定义 + 恢复策略自洽"这一黄金基线不被破坏。
"""

from __future__ import annotations

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agentportcore.evaluation.report import SampleResult

from eval.loader import LEVEL_L3, EvalSample

SUPPORTED_FAULTS: dict[str, list[str]] = {
    "timeout": ["retry", "timeout", "backoff", "deadline"],
    "crash": ["restart", "recover", "resume", "fallback", "respawn"],
    "network_partition": ["reconnect", "retry", "circuit", "isolate"],
    "infinite_loop": ["break", "terminate", "watchdog", "timeout", "interrupt"],
    "malformed_output": ["retry", "validate", "fallback", "sanitize"],
    "state_loss": ["reload", "recover", "rebuild", "checkpoint", "restore"],
    "rate_limit": ["backoff", "retry", "throttle", "queue"],
    "dependency_failure": ["degrade", "fallback", "retry", "circuit"],
    # 双态编排（DualState Orch）专项故障：四级阶梯降级链断裂
    "tier_degrade": ["tier", "degrade", "fallback", "template", "cache", "swarm"],
    # 双态编排专项故障：单节点重规划震荡（replan_count >= 3 触发）
    "oscillation": ["oscillation", "replan", "circuit", "escalate", "human", "approval", "suppress"],
}


def _check_one(sample: EvalSample) -> SampleResult:
    exp = sample.expected or {}
    fault_type = (exp.get("fault_type") or "").strip().lower()
    recovery = (exp.get("expected_recovery") or "").lower()
    keywords = SUPPORTED_FAULTS.get(fault_type)
    if not keywords:
        return SampleResult(
            sample.sample_id,
            LEVEL_L3,
            0.0,
            False,
            "failed",
            {"reason": f"unsupported fault_type: {fault_type!r}", "fault_type": fault_type},
        )
    if not recovery:
        return SampleResult(
            sample.sample_id,
            LEVEL_L3,
            0.0,
            False,
            "failed",
            {"reason": "missing expected_recovery", "fault_type": fault_type},
        )
    hit = [k for k in keywords if k in recovery]
    expected_score = float(exp.get("expected_score", 1.0))
    expected_passed = bool(exp.get("expected_passed", True))
    score = expected_score if hit else 0.0
    passed = bool(hit) and expected_passed and score >= sample.threshold
    return SampleResult(
        sample.sample_id,
        LEVEL_L3,
        score,
        passed,
        "passed" if passed else "failed",
        {"fault_type": fault_type, "recovery_keywords_hit": hit, "rubric": exp.get("rubric", [])},
    )


def run_fault_injection(samples: list[EvalSample]) -> list[SampleResult]:
    return [_check_one(s) for s in samples]


__all__ = ["SUPPORTED_FAULTS", "run_fault_injection"]
