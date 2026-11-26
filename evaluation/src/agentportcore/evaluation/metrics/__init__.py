"""评测 metric 注册与工厂。

- :mod:`agentportcore.evaluation.metrics.official`：基于 Langfuse scorer 注册表
  的 LLM-Judge / 确定性 scorer 调度（惰性导入，避免内核轻量导入时拉起重依赖）。
- :mod:`agentportcore.evaluation.metrics.adapters`：官方框架（opa-py-wasm /
  OTel / Chaos Toolkit / locust）→ 归一化评分的薄适配层。
- :mod:`agentportcore.evaluation.metrics.custom`：纯自研补充 metric。
"""

from agentportcore.evaluation.metrics.arena import ArenaComparison, compare_versions

__all__ = ["ArenaComparison", "compare_versions"]