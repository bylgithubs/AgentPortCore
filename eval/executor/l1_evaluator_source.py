"""Langfuse 平台 code evaluator 源码：L1 确定性复算（粘贴到平台 UI 的 Code evaluator 中）。

依赖平台 runtime 注入的 ``EvaluationContext`` / ``EvaluationResult`` / ``Score``。
与本地离线门禁共享 ``eval.l1_gate.l1_code_evaluator`` 同一核心函数，保证线上线下口径一致。
本文件不可本地直接执行（无平台注入类），由 ``eval.executor`` 在沙箱中执行。
"""

from eval.l1_gate import l1_code_evaluator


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

    result = l1_code_evaluator(
        input=ctx.observation.input,
        output=ctx.observation.output,
        expected_output=expected_output,
        metadata=item_metadata,
    )
    if result is None:
        return EvaluationResult(scores=[])
    return EvaluationResult(
        scores=[
            Score(
                name=result["name"],
                value=result["value"],
                data_type="NUMERIC",
                comment=result.get("comment"),
                metadata=result.get("metadata"),
            )
        ]
    )