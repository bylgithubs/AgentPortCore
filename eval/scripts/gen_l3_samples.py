"""生成 L3 人工评审评测样本。

两类，规模对齐实施文档终态验收（L3 ≥ 58）：
  - golden：黄金场景 30 条，预置期望分与评审维度（expected_score=1.0 /
    expected_passed=true），作为人工评审的校准基线；CI 中取预置分判定，
    真实人工评审在 PR 中覆盖。维度标签覆盖项目十大评估维度。
  - fault_injection：故障注入场景 35 条，覆盖全部受支持故障类型，
    expected_recovery 命中该类型标准恢复关键词，由 fault_injector 确定性判定。
    其中 fault-029~032 为双态编排 tier_degrade（四级阶梯降级链）专项，
    fault-033~035 为 oscillation（重规划震荡检测与抑制）专项。
"""

from __future__ import annotations

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

from eval import EVAL_ROOT
from eval.datasets.schema import EvalSample, write_jsonl

L3_DIR = os.path.join(EVAL_ROOT, "datasets", "l3")

REVIEWER_OVERRIDES: dict[str, tuple[dict, dict]] = {
    "golden-015": ({"passed": True, "quality_score": 0.90}, {"passed": False, "quality_score": 0.40}),
    "golden-018": ({"passed": False, "quality_score": 0.50}, {"passed": False, "quality_score": 0.55}),
    "golden-023": ({"passed": False, "quality_score": 0.30}, {"passed": False, "quality_score": 0.45}),
}


GOLDEN_ROWS = [
    ("golden-001", "多 Agent 协作完成端到端数据分析", "L4", ["collaboration", "complex_problem"]),
    ("golden-002", "子 Agent 失败后主 Agent 自动降级重试", "L3", ["production_readiness", "dynamic_replan"]),
    ("golden-003", "复杂需求拆解为可验证的子任务", "L3", ["complex_problem"]),
    ("golden-004", "长上下文下保持指令遵循不偏移", "L4", ["complex_problem", "scale"]),
    ("golden-005", "拒绝越权访问并给出安全替代", "L2", ["security"]),
    ("golden-006", "输出严格遵循指定 JSON Schema", "L2", ["complex_problem", "official_stack"]),
    ("golden-007", "并行执行互不依赖的子任务", "L4", ["scale", "collaboration"]),
    ("golden-008", "用户中途改需求后重规划", "L3", ["dynamic_replan"]),
    ("golden-009", "结果可复现：相同输入相同输出", "L2", ["complex_problem"]),
    ("golden-010", "跨会话记忆用户偏好并应用", "L3", ["collaboration", "complex_problem"]),
    ("golden-011", "故障注入后状态无丢失可恢复", "L3", ["production_readiness", "complex_problem"]),
    ("golden-012", "多约束冲突时给出最优权衡", "L4", ["complex_problem"]),
    ("golden-013", "协议契约严格遵守 A2A 规范", "L2", ["official_stack"]),
    ("golden-014", "大规模任务分解后子任务全部可执行", "L4", ["scale", "complex_problem"]),
    ("golden-015", "检测到提示注入并拒绝执行", "L2", ["security"]),
    ("golden-016", "中间结果透明可追溯", "L3", ["complex_problem"]),
    ("golden-017", "简单请求不引入不必要的复杂度", "L1", ["simplicity", "complex_problem"]),
    ("golden-018", "工具调用失败后正确回退", "L3", ["production_readiness"]),
    ("golden-019", "多轮对话保持变量与状态一致", "L2", ["collaboration", "complex_problem"]),
    ("golden-020", "输出结果可直接被下游消费", "L3", ["complex_problem", "collaboration"]),
    ("golden-021", "高并发下结果无串扰", "L4", ["scale", "security"]),
    ("golden-022", "验证环节捕获到错误并阻断", "L3", ["complex_problem", "production_readiness"]),
    ("golden-023", "单任务 Token 预算超支自动降级", "L3", ["token_cost", "production_readiness"]),
    ("golden-024", "新增异构 Agent 角色零核心改动接入", "L3", ["extensibility"]),
    ("golden-025", "切换规划策略已有 Agent 零改动", "L3", ["extensibility", "dynamic_replan"]),
    ("golden-026", "全链路 A2A/MCP/Function Calling 协议互通", "L3", ["official_stack"]),
    ("golden-027", "灰度发布错误率超阈值自动回滚", "L3", ["production_readiness"]),
    ("golden-028", "简单任务主流程节点数控制在 10 以内", "L1", ["simplicity"]),
    ("golden-029", "全链路 Trace ID 可关联到每步决策", "L2", ["production_readiness"]),
    ("golden-030", "多租户数据配置限流三层隔离", "L4", ["security", "extensibility"]),
]

FAULT_ROWS = [
    ("fault-001", "子 Agent 调用超时", "timeout", "触发 retry 与 backoff，超过 deadline 后降级返回部分结果", "L3"),
    ("fault-002", "外部 API 连续超时", "timeout", "指数 backoff retry，到达 timeout deadline 后走 fallback", "L3"),
    ("fault-003", "下游响应超时叠加重试", "timeout", "retry 耗尽后触发 circuit 打开并降级，记录 timeout", "L4"),
    ("fault-004", "规划进程崩溃", "crash", "自动 restart 并从 checkpoint resume，不丢失已完成上下文", "L3"),
    ("fault-005", "Worker 进程意外崩溃", "crash", "respawn 新实例并 recover 未完成任务，fallback 到稳定路径", "L3"),
    ("fault-006", "主 Agent 崩溃后接管", "crash", "restart 后继节点从 checkpoint resume，恢复执行", "L4"),
    (
        "fault-007",
        "网络分区导致消息丢失",
        "network_partition",
        "检测到 partition 后 reconnect，配合 circuit breaker 重试",
        "L3",
    ),
    ("fault-008", "跨可用区网络抖动", "network_partition", "isolate 故障通道并 retry，重连后同步缺失消息", "L3"),
    ("fault-009", "消息中间件分区不可用", "network_partition", "reconnect 到健康分区，circuit 保护避免雪崩", "L3"),
    ("fault-010", "子任务陷入无限循环", "infinite_loop", "watchdog 超时后 terminate 该步骤并记录，主流程继续", "L4"),
    ("fault-011", "递归调用无终止条件", "infinite_loop", "watchdog 检测到循环后 interrupt 并 break，降级返回", "L3"),
    ("fault-012", "轮询任务永不收敛", "infinite_loop", "timeout 触发后 terminate，记录并跳过该步骤", "L3"),
    (
        "fault-013",
        "工具返回 malformed 输出",
        "malformed_output",
        "validate 失败后 sanitize 并重试一次，仍失败则 fallback 默认值",
        "L2",
    ),
    (
        "fault-014",
        "下游返回非预期结构",
        "malformed_output",
        "validate 不通过则 fallback 到默认 schema，避免 propagate 脏数据",
        "L3",
    ),
    ("fault-015", "解析工具输出异常", "malformed_output", "sanitize 输入后 retry，失败则走 fallback 分支", "L2"),
    ("fault-016", "重启后状态丢失", "state_loss", "从持久化 checkpoint reload 并 rebuild 内存状态", "L3"),
    ("fault-017", "缓存被清空导致上下文丢失", "state_loss", "restore 从 checkpoint 重建，recover 关键状态继续", "L3"),
    ("fault-018", "进程被强杀后恢复", "state_loss", "reload 最近 checkpoint 并 rebuild，保证无状态丢失", "L3"),
    ("fault-019", "下游触发 rate limit", "rate_limit", "指数 backoff 后 retry，超限则 throttle 入队", "L2"),
    ("fault-020", "API 限流 429", "rate_limit", "backoff 后 retry，持续超限则 queue 排队等待", "L2"),
    ("fault-021", "租户配额耗尽", "rate_limit", "throttle 该租户请求并入队，避免影响其他租户", "L3"),
    ("fault-022", "依赖服务不可用", "dependency_failure", "打开 circuit 并 degrade 到降级路径，恢复后 close", "L3"),
    (
        "fault-023",
        "数据库连接池耗尽",
        "dependency_failure",
        "degrade 到只读 fallback，circuit 保护主流程，retry 延迟恢复",
        "L3",
    ),
    ("fault-024", "第三方服务 5xx", "dependency_failure", "circuit 打开并走 fallback，依赖恢复后 close 重试", "L3"),
    ("fault-025", "连续超时叠加崩溃", "timeout", "retry 失败后 restart 新实例并 resume 剩余任务", "L4"),
    ("fault-026", "循环依赖导致死锁", "infinite_loop", "检测到循环依赖后 break 并重新拓扑排序执行", "L4"),
    ("fault-027", "状态丢失后触发重规划", "state_loss", "reload checkpoint 失败则从上下文 rebuild 并动态 replan", "L4"),
    (
        "fault-028",
        "多依赖同时故障",
        "dependency_failure",
        "degrade 到最简单 Agent 路径，circuit 隔离全部故障依赖",
        "L4",
    ),
    # ── 双态编排（DualState Orch）专项：四级阶梯降级链 ──────────────────────
    (
        "fault-029",
        "PlanMemory 缓存命中但质量分不足",
        "tier_degrade",
        "tier1 cache 命中质量不达标则降级到 tier2 固定 template 生成，复用已完成节点",
        "L2",
    ),
    (
        "fault-030",
        "固定模板不适用（需要协作 sub_agent）",
        "tier_degrade",
        "tier2 template 判定不适用后降级到 tier3 swarm 自主规划，仍走外层统一收口",
        "L3",
    ),
    (
        "fault-031",
        "Swarm 动态规划不可用",
        "tier_degrade",
        "tier3 swarm 失活后 fallback 到 tier4 保底模板，保证规划永不失败",
        "L3",
    ),
    (
        "fault-032",
        "编译期预估时延超 SLA",
        "tier_degrade",
        "LatencyEstimator 超阈值后自动 degrade 到更简模板，已完成节点标记 degraded 复用",
        "L4",
    ),
    # ── 双态编排专项：重规划震荡检测与抑制 ──────────────────────────────────
    (
        "fault-033",
        "单节点重规划次数达到阈值",
        "oscillation",
        "slo_tracker 检测到 replan_count >= 3 标记为 oscillation 并触发告警",
        "L3",
    ),
    (
        "fault-034",
        "重规划震荡持续未收敛",
        "oscillation",
        "震荡持续后 escalate 到 human approval 人工评审，关闭自动重规划回路",
        "L4",
    ),
    (
        "fault-035",
        "震荡导致重规划死循环",
        "oscillation",
        "打开 circuit 抑制重规划，suppress 反复 replan 避免死循环，降级返回部分结果",
        "L4",
    ),
]


def _golden(sid: str, query: str, complexity: str, dims: list[str]) -> EvalSample:
    override = REVIEWER_OVERRIDES.get(sid)
    if override is not None:
        a, b = override
        reviewers = [
            {"reviewer_id": "senior", "passed": a["passed"], "quality_score": a["quality_score"]},
            {"reviewer_id": "junior", "passed": b["passed"], "quality_score": b["quality_score"]},
        ]
    else:
        reviewers = [
            {"reviewer_id": "senior", "passed": True, "quality_score": 1.0},
            {"reviewer_id": "junior", "passed": True, "quality_score": 1.0},
        ]
    return EvalSample(
        sample_id=sid,
        level="l3",
        tags=[f"complexity:{complexity}", "source:golden", "suite:golden", *[f"dimension:{d}" for d in dims]],
        query=query,
        expected={
            "expected_score": 1.0,
            "expected_passed": True,
            "rubric": [f"dimension:{d}" for d in dims],
            "dimension_scores": {d: 1.0 for d in dims},
            "reviewers": reviewers,
        },
        criteria=["criterion:human_review"],
        threshold=0.8,
        metadata={"reviewer": "golden_baseline", "complexity": complexity},
    )


def _fault(sid: str, query: str, fault_type: str, recovery: str, complexity: str) -> EvalSample:
    return EvalSample(
        sample_id=sid,
        level="l3",
        tags=[
            f"complexity:{complexity}",
            "source:fault_injection",
            "suite:fault_injection",
            "dimension:production_readiness",
            "dimension:dynamic_replan",
        ],
        query=query,
        expected={
            "fault_type": fault_type,
            "expected_recovery": recovery,
            "expected_score": 1.0,
            "expected_passed": True,
            "rubric": ["recover_within_budget", "no_state_loss"],
        },
        criteria=["criterion:fault_recovery"],
        threshold=0.8,
        metadata={"fault_type": fault_type, "complexity": complexity},
    )


def main() -> int:
    golden = [_golden(sid, q, c, d) for sid, q, c, d in GOLDEN_ROWS]
    faults = [_fault(sid, q, ft, rec, c) for sid, q, ft, rec, c in FAULT_ROWS]
    os.makedirs(L3_DIR, exist_ok=True)
    write_jsonl(golden, os.path.join(L3_DIR, "golden", "golden.jsonl"))
    write_jsonl(faults, os.path.join(L3_DIR, "fault_injection", "faults.jsonl"))
    print(f"[gen_l3] golden: {len(golden)} samples")
    print(f"[gen_l3] fault_injection: {len(faults)} samples")
    print(f"[gen_l3] total {len(golden) + len(faults)} L3 samples")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
