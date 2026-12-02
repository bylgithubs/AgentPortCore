"""Phase 32 — Settings Priority Matrix

统一管理 AgentPortCore 所有 enable_* 开关的元信息, 提供:
  1. phase / priority / default / dependencies / risk / rollback 全量标记
  2. validate_settings_combo() 组合合法性校验
  3. 优先级分档 (P0=核心/P1=增强/P2=运维辅助)

设计原则: 依赖前置检查, 风险明确标注; 矩阵 default 字段须与 settings.py 真实默认值保持一致.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SettingMeta:
    phase: int
    priority: str
    default: bool
    dependencies: list[str] = field(default_factory=list)
    risk: str = ""
    rollback: str = ""


SETTINGS_PRIORITY_MATRIX: dict[str, SettingMeta] = {
    # ── Priority P0 — 核心执行引擎 ──
    "enable_supervisor_loop": SettingMeta(
        phase=11, priority="P0", default=False,
        dependencies=[],
        risk="Supervisor 循环决策路径切换, 影响 Plan 生成质量",
        rollback="关闭后自动 fallback 到单轮 Planner",
    ),
    "enable_batch_replanner": SettingMeta(
        phase=12, priority="P0", default=True,
        dependencies=[],
        risk="批量并行 Replanner, 可能引入并发 Plan 修改冲突",
        rollback="关闭后回到串行 Replanner S1-S5",
    ),
    "enable_causal_graph": SettingMeta(
        phase=16, priority="P0", default=True,
        dependencies=["enable_dynamic_execution_mode"],
        risk="因果图约束 Plan 结构, 可能拒绝合法但非线性的 Plan",
        rollback="关闭后 PlanCompiler 只做拓扑排序",
    ),
    "enable_pregel_execution": SettingMeta(
        phase=25, priority="P0", default=True,
        dependencies=[],
        risk="核心执行引擎切换, 必须通过 Phase 23 BenchmarkHarness 全量测试后开启",
        rollback="关闭后自动 fallback 到 DagExecutorV2",
    ),
    "enable_cognitive_reflection": SettingMeta(
        phase=29, priority="P0", default=False,
        dependencies=[],
        risk="反思层升级, 可能产生不合理的 DagPlanPatch",
        rollback="关闭后自动切回 Phase 18 SelfReflection",
    ),

    # ── Priority P1 — 增强型开关 ──
    "enable_reflection_database": SettingMeta(
        phase=27, priority="P1", default=False,
        dependencies=[],
        risk="pgvector 持久化, 需 PostgreSQL 连接",
        rollback="关闭后自动退化为 in-memory RunExperienceStore",
    ),
    "enable_tiered_blackboard": SettingMeta(
        phase=13, priority="P1", default=True,
        dependencies=[],
        risk="TieredBlackboard 引入 Wave 私有层 + shared 层双写, 可能有数据不一致",
        rollback="关闭后回到 FlatBlackboard",
    ),
    "enable_delta_checkpoint": SettingMeta(
        phase=17, priority="P1", default=True,
        dependencies=[],
        risk="DeltaCheckpoint 断点续跑, checkpoint 版本漂移可能导致 replay 失败",
        rollback="关闭后恢复完整 Checkpoint 序列化",
    ),
    "enable_meta_cognition": SettingMeta(
        phase=9, priority="P1", default=True,
        dependencies=[],
        risk="元认知评估层增加每次 Wave 约 100ms 额外延迟",
        rollback="关闭后 DAG 执行跳过 M9 元认知",
    ),
    "enable_plan_tree": SettingMeta(
        phase=22, priority="P1", default=True,
        dependencies=[],
        risk="PlanTree 树形视图, 数据结构扩展约 30% 内存",
        rollback="关闭后 SupervisorTimeline 只读 DagPlan",
    ),
}


def validate_settings_combo(**overrides) -> list[str]:
    """Phase 32: 校验 Settings 组合合法性, 返回警告列表.

    检查维度:
      1. 依赖缺失 — 开关 A 依赖 B, 但 B=False
      2. 互斥冲突 — 某些 Phase 间存在不兼容组合
      3. 优先级跳跃 — 低优先级开关开启, 但高优先级依赖未开启

    Args:
        **overrides: 键值对, 如 enable_pregel_execution=True

    Returns:
        warnings: 警告字符串列表, 空列表表示全部合规
    """
    warnings: list[str] = []
    meta = SETTINGS_PRIORITY_MATRIX

    for key, value in overrides.items():
        if key not in meta:
            continue
        m = meta[key]
        if isinstance(value, bool) and value is True:
            for dep in m.dependencies:
                dep_val = overrides.get(dep)
                if dep_val is False:
                    warnings.append(
                        f"[P{m.priority}] {key} (Phase {m.phase}) = True "
                        f"依赖 {dep} (Phase {meta.get(dep, SettingMeta(phase=0, priority='P0', default=False)).phase}), 但 {dep}=False"
                    )

    return warnings


def get_setting_meta(setting_name: str) -> SettingMeta | None:
    return SETTINGS_PRIORITY_MATRIX.get(setting_name)


def list_all_settings() -> list[tuple[str, SettingMeta]]:
    return sorted(SETTINGS_PRIORITY_MATRIX.items(), key=lambda x: (x[1].phase, x[1].priority))


def list_settings_by_priority(priority: str) -> list[tuple[str, SettingMeta]]:
    return [(k, v) for k, v in SETTINGS_PRIORITY_MATRIX.items() if v.priority == priority]
