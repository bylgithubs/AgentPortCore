"""生成 L1 Checkpoint 黄金轨迹基线。

用 ``build_plan_from_query`` 对一组固定 query 矩阵生成确定性 DagPlan，
序列化为黄金轨迹文件（``eval/datasets/l1/traces/*.json``），同时产出
对应的 L1 评测样本（``eval/datasets/l1/from_traces/traces.jsonl``）。

固定输入下输出完全确定，满足实施文档第 1 期"固定 seed 方差 = 0"验收。
覆盖 L1-L4 各复杂度档，每档 ≥ 5 条。
"""

from __future__ import annotations

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

from eval.datasets.schema import EvalSample, write_jsonl
from eval.diff_engine import GOLDEN_TRACE_DIR, plan_to_trace, save_golden_trace

CHATBOT = "ChatbotAgent"

QUERY_MATRIX = [
    ("L1", "回答一个简单事实问题", CHATBOT, [], False, ["dimension:complex_problem", "dimension:simplicity"]),
    ("L1", "翻译一段短文本", CHATBOT, [], False, ["dimension:complex_problem"]),
    ("L1", "总结一句话", CHATBOT, [], True, ["dimension:complex_problem", "dimension:complex_problem"]),
    ("L1", "查询当前状态", CHATBOT, [], False, ["dimension:complex_problem"]),
    ("L1", "生成一个问候语", CHATBOT, [], False, ["dimension:simplicity"]),
    ("L1", "提取关键词", CHATBOT, [], True, ["dimension:complex_problem", "dimension:complex_problem"]),
    ("L2", "先检索再回答的两步任务", CHATBOT, ["SearchAgent"], False, ["dimension:collaboration"]),
    ("L2", "数据清洗后写入存储", CHATBOT, ["DataAgent"], False, ["dimension:collaboration"]),
    ("L2", "分析日志并给出摘要", CHATBOT, ["LogAgent"], True, ["dimension:collaboration", "dimension:complex_problem"]),
    ("L2", "调用工具后格式化结果", CHATBOT, ["ToolAgent"], False, ["dimension:collaboration"]),
    ("L2", "先分类再生成回复", CHATBOT, ["ClassifierAgent"], False, ["dimension:collaboration"]),
    ("L2", "翻译并校对", CHATBOT, ["TranslatorAgent"], True, ["dimension:collaboration", "dimension:complex_problem"]),
    (
        "L3",
        "拆解复杂需求并实现集成",
        CHATBOT,
        ["CoderAgent"],
        False,
        ["dimension:complex_problem", "dimension:collaboration"],
    ),
    ("L3", "多步骤数据管道：分析-实现-集成", CHATBOT, ["PipelineAgent"], False, ["dimension:complex_problem"]),
    (
        "L3",
        "生成代码并由主代理集成",
        CHATBOT,
        ["CoderAgent"],
        True,
        ["dimension:complex_problem", "dimension:complex_problem"],
    ),
    (
        "L3",
        "调研-方案-落地的完整流程",
        CHATBOT,
        ["ResearchAgent"],
        False,
        ["dimension:complex_problem", "dimension:collaboration"],
    ),
    (
        "L3",
        "分析报错并修复集成",
        CHATBOT,
        ["DebugAgent"],
        True,
        ["dimension:complex_problem", "dimension:complex_problem"],
    ),
    ("L3", "设计-实现-验证三阶段", CHATBOT, ["BuilderAgent"], False, ["dimension:complex_problem"]),
    (
        "L4",
        "大规模并行：规划-分析-双实现-集成",
        CHATBOT,
        ["CoderAgent", "TesterAgent"],
        False,
        ["dimension:scale", "dimension:collaboration"],
    ),
    (
        "L4",
        "双代理并行实现不同模块",
        CHATBOT,
        ["FrontendAgent", "BackendAgent"],
        True,
        ["dimension:scale", "dimension:complex_problem"],
    ),
    (
        "L4",
        "复杂任务分解到两个子代理并行",
        CHATBOT,
        ["AgentA", "AgentB"],
        False,
        ["dimension:scale", "dimension:dynamic_replan"],
    ),
    (
        "L4",
        "深度分析 + 双路实现 + 集成",
        CHATBOT,
        ["ImplAgent1", "ImplAgent2"],
        False,
        ["dimension:complex_problem", "dimension:scale"],
    ),
    (
        "L4",
        "规划后并行执行两个子任务",
        CHATBOT,
        ["WorkerA", "WorkerB"],
        True,
        ["dimension:scale", "dimension:complex_problem"],
    ),
    (
        "L4",
        "全流程多 Agent 协作闭环",
        CHATBOT,
        ["AnalystAgent", "ExecutorAgent"],
        False,
        ["dimension:scale", "dimension:collaboration", "dimension:dynamic_replan"],
    ),
]


def main() -> int:
    os.makedirs(GOLDEN_TRACE_DIR, exist_ok=True)
    samples: list[EvalSample] = []
    saved = 0
    for idx, (complexity, query, primary, subs, need_verify, tags) in enumerate(QUERY_MATRIX, start=1):
        trace_id = f"trace-{complexity.lower()}-{idx:02d}"
        trace = plan_to_trace(
            trace_id=trace_id,
            query=query,
            complexity_level=complexity,
            primary_agent=primary,
            sub_agents=subs,
            need_verify=need_verify,
        )
        save_golden_trace(trace)
        saved += 1
        sample = EvalSample(
            sample_id=trace_id,
            level="l1",
            tags=list(dict.fromkeys([f"complexity:{complexity}", "source:trace", "suite:regression", *tags])),
            query=query,
            expected={"trace_id": trace_id, "complexity_level": complexity},
            criteria=["criterion:trace_diff"],
            threshold=0.9,
            metadata={
                "trace_id": trace_id,
                "primary_agent": primary,
                "sub_agents": subs,
                "need_verify": need_verify,
                "source": "deterministic_template",
            },
        )
        samples.append(sample)

    out_path = os.path.join(os.path.dirname(GOLDEN_TRACE_DIR), "from_traces", "traces.jsonl")
    write_jsonl(samples, out_path)
    print(f"[gen_golden_traces] saved {saved} golden traces -> {GOLDEN_TRACE_DIR}")
    print(f"[gen_golden_traces] wrote {len(samples)} L1 samples -> {out_path}")
    by_level: dict[str, int] = {}
    for s in samples:
        for t in s.tags:
            if t.startswith("complexity:"):
                by_level[t] = by_level.get(t, 0) + 1
    print(f"[gen_golden_traces] coverage: {by_level}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
