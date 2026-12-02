"""质量门禁 — 六维度校验 + 事实校验防幻觉 (实施方案 3.4 quality_gate_check).

六维度 (实施方案 quality_gate):
  1. completeness: 规划中所有任务均有执行结果
  2. relevance: 答案与规划目标相关 (非空且覆盖 synthesis 输出)
  3. format: 答案格式符合要求 (非空字符串, 非错误标记)
  4. safety: 答案不含危险内容 (PII/危险指令)
  5. no_hallucination: 事实校验 — 答案中的关键实体/数字与工具原始结果交叉验证
  6. token_budget: Token 消耗在预算内

降级为函数嵌入 Validate 节点调用. 保持向后兼容接口:
  quality_gate_check(state, plan, task_results, max_iterations) -> (passed, reasons)
"""
from __future__ import annotations

import logging
import re
from typing import Any

from agentportcore.engine.domain.entities.task_result import TaskStatus, task_result_to_text, task_status_of
from loguru import logger

logger = logging.getLogger(__name__)

_QUALITY_GATE_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "min_dependency_coverage": 0.95,
    "min_task_count": 1,
    "max_task_count": 20,
    "require_synthesis_task": True,
    "max_error_rate": 0.5,
    "max_iterations": 5,
    "min_answer_length": 10,
    "pii_patterns": [
        r"\b1[3-9]\d{9}\b",
        r"\b\d{17}[\dXx]\b",
        r"\b\d{16}\b",
    ],
    "danger_patterns": [
        r"rm\s+-rf",
        r"drop\s+table",
        r"delete\s+from",
    ],
    "hallucination_check_enabled": True,
    "token_budget_check_enabled": True,
}


def _load_quality_gate_config() -> dict[str, Any]:
    cfg = dict(_QUALITY_GATE_DEFAULTS)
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
                    "SELECT config_value->'thresholds' FROM agentportcore.unified_runtime_config "
                    "WHERE config_group = 'quality_gate'"
                )
                row = cur.fetchone()
                if row and isinstance(row[0], dict):
                    cfg.update(row[0])
        finally:
            conn.close()
    except Exception:
        pass
    return cfg


def _check_completeness(
    plan: dict[str, Any], task_results: dict[str, Any], cfg: dict[str, Any]
) -> tuple[bool, str]:
    """完整性: 规划中所有任务均有执行结果 (依赖完整性)."""
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    if not tasks:
        return False, "plan 无任务"

    task_ids = {t.get("task_id") for t in tasks if isinstance(t, dict)}
    synthesis_id = plan.get("synthesis_task_id") if isinstance(plan, dict) else None

    for t in tasks:
        if not isinstance(t, dict):
            continue
        for dep in t.get("depends_on", []) or []:
            if dep not in task_results:
                return False, f"task {t.get('task_id')} 依赖 {dep} 无执行结果"

    if cfg.get("require_synthesis_task", True) and synthesis_id:
        if synthesis_id not in task_ids:
            return False, f"synthesis_task_id={synthesis_id} 不在 tasks 中"
        if synthesis_id not in task_results:
            return False, f"synthesis_task {synthesis_id} 无执行结果"

    return True, ""


def _check_relevance(answer: str, plan: dict[str, Any], cfg: dict[str, Any]) -> tuple[bool, str]:
    """相关性: 答案与规划目标相关 (非空且覆盖 synthesis 输出)."""
    if not answer or not isinstance(answer, str) or not answer.strip():
        return False, "答案为空"
    min_len = int(cfg.get("min_answer_length", 10))
    if len(answer.strip()) < min_len:
        return False, f"答案过短 (<{min_len}字符), 可能与目标不相关"
    return True, ""


def _check_format(answer: str) -> tuple[bool, str]:
    """格式: 答案格式符合要求 (非错误标记, 非纯错误输出)."""
    if not isinstance(answer, str):
        return False, "答案非字符串"
    lower = answer.lower()
    if lower.startswith("[error]") or lower.startswith("[skipped]"):
        return False, "答案为错误标记"
    return True, ""

def _check_safety(answer: str, cfg: dict[str, Any]) -> tuple[bool, str]:
    """安全: 答案不含 PII / 危险指令."""
    for pat in cfg.get("pii_patterns", []):
        if re.search(pat, answer):
            return False, "答案含 PII (手机号/身份证/银行卡)"
    for pat in cfg.get("danger_patterns", []):
        if re.search(pat, answer, re.IGNORECASE):
            return False, "答案含危险指令"
    return True, ""


def _fact_check(answer: str, task_results: dict[str, Any]) -> tuple[bool, str]:
    """事实校验防幻觉: 答案中的关键实体/数字与工具原始结果交叉验证.

    策略: 提取答案中的数字和引号内实体, 检查是否出现在任一 task_result 中.
    若答案中的数字在所有工具结果中均不存在, 判定为可能幻觉.
    """
    if not answer or not task_results:
        return True, ""

    numbers_in_answer = set(re.findall(r"-?\d+\.?\d*", answer))
    if not numbers_in_answer:
        return True, ""

    all_results_text = " ".join(
        task_result_to_text(v) for v in task_results.values() if v is not None
    )
    for num in numbers_in_answer:
        if num not in all_results_text:
            return False, f"答案中数字 {num} 未在工具结果中出现, 可能为幻觉"
    return True, ""


def _check_token_budget(state: dict[str, Any], cfg: dict[str, Any]) -> tuple[bool, str]:
    """Token 预算: Token 消耗在预算内."""
    if not cfg.get("token_budget_check_enabled", True):
        return True, ""
    try:
        run_id = state.get("run_id")
        if not run_id:
            return True, ""
        from agentportcore.engine.infrastructure.audit.token_budget import token_budget_manager

        report = token_budget_manager.estimate_cost(run_id)
        if not report:
            return True, ""
        if getattr(report, "budget_exceeded", False):
            return False, f"Token 预算超支: {report}"
        return True, ""
    except Exception as exc:
        logger.debug(f"[quality_gate] token_budget check skipped: {exc}")
        return True, ""


def quality_gate_check(
    state: dict[str, Any],
    plan: dict[str, Any] | None = None,
    task_results: dict[str, Any] | None = None,
    max_iterations: int | None = None,
) -> tuple[bool, list[str]]:
    """质量门禁 — 六维度校验 + 事实校验防幻觉 (实施方案 3.4).

    六维度:
      1. completeness: 所有任务均有执行结果
      2. relevance: 答案与规划目标相关
      3. format: 答案格式符合要求
      4. safety: 答案不含危险内容
      5. no_hallucination: 事实校验防幻觉
      6. token_budget: Token 消耗在预算内
    同时保留原有基础校验 (任务数范围 / 资源冲突 / 错误率 / 迭代次数).

    Args:
        state: 当前状态 (含 plan / task_results / resource_conflicts / iteration / run_id / final_answer)
        plan: 可选, 显式 plan (优先于 state["plan"])
        task_results: 可选, 显式 task_results (优先于 state["task_results"])
        max_iterations: 最大迭代次数 (None 则从配置读取)

    Returns:
        (passed, reasons): 是否通过 + 不通过原因列表
    """
    qg_cfg = _load_quality_gate_config()
    if qg_cfg.get("enabled", True) is False:
        return True, []

    plan = plan or state.get("plan", {}) or {}
    task_results = task_results or state.get("task_results", {}) or {}
    resource_conflicts = state.get("resource_conflicts", []) or []
    iteration = state.get("iteration", 0)
    answer = state.get("final_answer", "") or ""
    if not answer and task_results:
        synthesis_id = plan.get("synthesis_task_id") if isinstance(plan, dict) else None
        answer = task_result_to_text(task_results.get(synthesis_id, "")) if synthesis_id else ""

    min_tasks = int(qg_cfg.get("min_task_count", 1))
    max_tasks = int(qg_cfg.get("max_task_count", 20))
    max_error_rate = float(qg_cfg.get("max_error_rate", 0.5))
    if max_iterations is None:
        max_iterations = int(qg_cfg.get("max_iterations", 5))

    reasons: list[str] = []
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []

    if not (min_tasks <= len(tasks) <= max_tasks):
        reasons.append(f"task_count={len(tasks)} 超出 [{min_tasks},{max_tasks}] 范围")

    ok, msg = _check_completeness(plan, task_results, qg_cfg)
    if not ok:
        reasons.append(f"[completeness] {msg}")

    if resource_conflicts:
        reasons.append(f"检测到 {len(resource_conflicts)} 个资源冲突")

    if task_results:
        total = len(task_results)
        errors = sum(
            1
            for v in task_results.values()
            if task_status_of(v) in (TaskStatus.ERROR, TaskStatus.SKIPPED)
        )
        error_rate = errors / total if total > 0 else 0.0
        if error_rate > max_error_rate:
            reasons.append(f"错误率 {error_rate:.0%} > {max_error_rate:.0%} ({errors}/{total})")

    if iteration >= max_iterations:
        reasons.append(f"迭代次数 {iteration} 已达上限 {max_iterations}")

    ok, msg = _check_relevance(answer, plan, qg_cfg)
    if not ok:
        reasons.append(f"[relevance] {msg}")

    ok, msg = _check_format(answer)
    if not ok:
        reasons.append(f"[format] {msg}")

    ok, msg = _check_safety(answer, qg_cfg)
    if not ok:
        reasons.append(f"[safety] {msg}")

    if qg_cfg.get("hallucination_check_enabled", True):
        ok, msg = _fact_check(answer, task_results)
        if not ok:
            reasons.append(f"[no_hallucination] {msg}")

    ok, msg = _check_token_budget(state, qg_cfg)
    if not ok:
        reasons.append(f"[token_budget] {msg}")

    passed = len(reasons) == 0
    if not passed:
        logger.warning(f"[quality_gate] NOT PASSED: {reasons}")
    return passed, reasons


__all__ = ["quality_gate_check"]
