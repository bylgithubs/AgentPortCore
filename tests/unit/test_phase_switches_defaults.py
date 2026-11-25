"""Phase 11-17 Settings 开关默认值锁定测试.

阶段 A (全能力激活) 已将 Phase 11-17 大部分能力开关默认翻转为 True,
仅保留两类默认 False:
  - enable_supervisor_loop: 弃用空开关, 执行逻辑无任何行为门控 (反思循环由
    dag_exec.execute_dag_with_replan 承载, 门控为 enable_batch_replanner 等);
  - supervisor_llm_decision_enabled: LLM 决策子开关, 默认走规则引擎。

本测试锁定阶段 A 之后的真实源码默认值。为彻底隔离运行时配置污染
(根目录 .env / 环境变量 / SettingsPriorityResolver 自定义源都会覆盖字段默认值,
导致直接实例化 Settings() 无法取到纯默认值), 通过 AST 解析 settings.py 源码
提取字段的 default 字面值, 精准断言"源码默认值未被误改"。
"""
from __future__ import annotations

import ast
from pathlib import Path


# settings.py 源码位置 (tests/unit/ → 上溯两级到项目根)
SETTINGS_PY = (
    Path(__file__).resolve().parents[2]
    / "engine"
    / "src"
    / "agentportcore"
    / "engine"
    / "config"
    / "settings.py"
)

# (field_name, expected_default) — 基准来源: settings.py 字段 default 字面值
PHASE11_17_DEFAULTS: list[tuple[str, bool]] = [
    ("enable_supervisor_loop", False),
    ("supervisor_llm_decision_enabled", False),
    ("enable_batch_replanner", True),
    ("enable_tiered_blackboard", True),
    ("federation_circuit_v2_enabled", True),
    ("enable_dynamic_execution_mode", True),
    ("enable_dynamic_mode_llm", True),
    ("enable_causal_graph", True),
    ("enable_delta_checkpoint", True),
]


def _extract_bool_defaults() -> dict[str, bool]:
    """AST 解析 settings.py, 提取 Settings 类中 bool 字段的 default 字面值."""
    tree = ast.parse(SETTINGS_PY.read_text(encoding="utf-8"))
    settings_cls = next(
        n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "Settings"
    )
    defaults: dict[str, bool] = {}
    for node in settings_cls.body:
        if not (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)):
            continue
        name = node.target.id
        val = node.value
        if isinstance(val, ast.Constant) and isinstance(val.value, bool):
            defaults[name] = val.value
        elif isinstance(val, ast.Call):
            for kw in val.keywords:
                if (
                    kw.arg == "default"
                    and isinstance(kw.value, ast.Constant)
                    and isinstance(kw.value.value, bool)
                ):
                    defaults[name] = kw.value.value
    return defaults


class TestPhase11_17SwitchDefaults:
    """锁定阶段 A 之后 Phase 11-17 开关的真实源码默认值."""

    def test_defaults_match_phase_a_baseline(self):
        source_defaults = _extract_bool_defaults()
        for field_name, expected in PHASE11_17_DEFAULTS:
            assert field_name in source_defaults, (
                f"Settings.{field_name} 在 settings.py 中未找到 bool 字面值默认值, "
                f"请确认字段定义未被重构."
            )
            actual = source_defaults[field_name]
            assert actual == expected, (
                f"Settings.{field_name} 源码默认值应为 {expected}, 实际为 {actual}. "
                f"与阶段 A 全能力激活基线不一致, 请同步 settings.py 默认值与本测试."
            )