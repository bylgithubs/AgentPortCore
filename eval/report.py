"""报告模型单一事实来源已迁入 ``agentportcore.evaluation``，本模块再导出。

额外提供门禁决策报告（``run_experiment`` 产出的 ``latest-gate.json``）到回归对比
所需 ``EvalReport`` 形状工件（``latest.json``）的纯函数转换，是
``regression_gate`` / CI baseline artifact 的单一派生来源。
"""

from agentportcore.evaluation.dimensions import LAYER_WEIGHTS
from agentportcore.evaluation.report import DimensionScore, EvalReport, SampleResult

__all__ = [
    "DimensionScore",
    "EvalReport",
    "SampleResult",
    "gate_report_to_eval_report",
]


def gate_report_to_eval_report(gate_report: dict) -> dict:
    """把 ``run_experiment`` 门禁决策报告转换为 ``EvalReport`` 兼容 dict。

    背景：``metrics/regression.compare_reports`` 读取 ``total_score`` /
    ``overall_pass`` / ``level_scores`` / ``counts`` / ``dimensions``（旧
    ``runner`` 产出的 ``EvalReport`` 形状）；门禁主入口 ``run_experiment`` 产出
    的是门禁决策形状（``l1`` / ``layers`` / ``decision``）。``runner`` 移除后无
    写入者再产出 ``EvalReport`` 形状的 ``latest.json``，导致回归步骤对比冻结陈旧
    数据。本函数在报告写出时派生该工件，使回归对比消费当次运行的实时数据。

    分层总分权重单一事实来源：``LAYER_WEIGHTS``，与 ``OnlineEvalEngine`` 在线
    聚合同口径。17 维维度分不在本地门禁报告中（A1：维度分唯一落库于 Langfuse），
    故 ``dimensions`` 留空；``compare_reports`` 对空维度兼容，本地文件回退路径
    仅做总分 / 分层 / pass 翻转对比，基线与候选均来自 Langfuse 时维度对比生效。
    """
    l1 = gate_report.get("l1") or {}
    layers = gate_report.get("layers") or {}
    layer_sources = {
        "l1": l1,
        "l2": layers.get("l2") or {},
        "l3": layers.get("l3") or {},
    }

    layer_avgs = {
        lvl: float(src.get("avg", 0.0) or 0.0) for lvl, src in layer_sources.items()
    }
    level_scores = {lvl: round(v, 6) for lvl, v in layer_avgs.items()}
    total_score = round(
        sum(LAYER_WEIGHTS.get(lvl, 0.0) * v for lvl, v in layer_avgs.items()), 6
    )

    counts: dict[str, dict[str, int]] = {}
    sample_count: dict[str, int] = {}
    for lvl, src in layer_sources.items():
        total = int(src.get("total", 0) or 0)
        failed = int(src.get("fail_count", 0) or 0)
        counts[lvl] = {"passed": max(total - failed, 0), "failed": failed, "skipped": 0}
        sample_count[lvl] = total

    return {
        "generated_at": gate_report.get("generated_at"),
        "level_scores": level_scores,
        "total_score": total_score,
        "overall_pass": gate_report.get("decision") == "PASS",
        "counts": counts,
        "sample_count": sample_count,
        "failures": gate_report.get("failures") or [],
        "dimensions": [],
        "data_source": {"authority": "local_gate", "report": "latest-gate.json"},
    }