"""Langfuse 平台 code evaluator 源码：L2 决策分类分复算（粘贴到平台 UI 的 Code evaluator 中）。

依赖平台 runtime 注入的 ``EvaluationContext`` / ``EvaluationResult`` / ``Score``。
与本地离线门禁共享 ``eval.l2_judge.l2_judge_evaluator`` 同一核心函数，保证线上线下口径一致。
仅取 ``l2_decision`` 分类分（PASS/FAIL，CATEGORICAL），数值分由 ``l2_judge_evaluator_source`` 单独产出。
本文件不可本地直接执行（无平台注入类），由项目自托管 code-eval-executor 在沙箱中执行。
"""

from eval.l2_judge import l2_judge_evaluator


def evaluate(ctx: EvaluationContext) -> EvaluationResult:
    experiment = ctx.experiment
    item_metadata: dict = {}
    expected_output = None
    if experiment is not None:
        if isinstance(experiment.item_metadata, dict):
            item_metadata = dict(experiment.item_metadata)
        expected_output = experiment.item_expected_output
    observation_metadata = ctx.observation.metadata
    if isinstance(observation_metadata, dict):
        for key, value in observation_metadata.items():
            item_metadata.setdefault(key, value)

    results = l2_judge_evaluator(
        input=ctx.observation.input,
        output=ctx.observation.output,
        expected_output=expected_output,
        metadata=item_metadata,
    )
    if not results:
        return EvaluationResult(scores=[])
    target = next((r for r in results if r.get("name") == "l2_decision"), None)
    if target is None:
        return EvaluationResult(scores=[])
    return EvaluationResult(
        scores=[
            Score(
                name=target["name"],
                value=target["value"],
                data_type="CATEGORICAL",
                comment=target.get("comment"),
                metadata=target.get("metadata"),
            )
        ]
    )