"""评测 harness 的 LLM / embeddings 配置解析（单一事实来源）。

对齐实施方案 §7 风险 #3「LLM-judge 端点指向项目已有 llm_gateway，避免新增外部依赖」：
DeepEval / Ragas 原生消费 OpenAI 兼容环境变量（``OPENAI_API_KEY`` /
``OPENAI_BASE_URL`` / ``OPENAI_MODEL``），本模块仅做显式覆盖与可用性判定，
不引入新的配置体系。

解析优先级（后者覆盖前者）：
- ``EVAL_LLM_MODEL`` > ``OPENAI_MODEL`` > 默认 ``gpt-4o-mini``
- ``EVAL_EMBEDDINGS_MODEL`` > ``OPENAI_EMBEDDINGS_MODEL`` > 默认 ``text-embedding-3-small``
- ``EVAL_LLM_BASE_URL`` > ``OPENAI_BASE_URL``
- ``EVAL_LLM_API_KEY`` > ``OPENAI_API_KEY``

默认（无 ``EVAL_USE_LLM=1`` 且无端点配置）下 ``available()`` 为 False，
runner 走确定性规则兜底，保证零外部依赖全绿（与 ``eval/runner.py`` 既有约定一致）。
本模块纯标准库，可离线导入与测试。
"""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_JUDGE_MODEL = "gpt-4o-mini"
DEFAULT_EMBEDDINGS_MODEL = "text-embedding-3-small"


@dataclass(frozen=True)
class LLMEvalConfig:
    """LLM-judge 与 embeddings 配置快照。"""

    model: str
    embeddings_model: str
    base_url: str | None
    api_key: str | None
    use_llm: bool

    @property
    def available(self) -> bool:
        """是否具备真实 LLM 评测条件：显式启用 且（有 key 或有 base_url）。"""
        if not self.use_llm:
            return False
        return bool(self.api_key) or bool(self.base_url)

    def to_env(self) -> dict[str, str]:
        """导出为 OpenAI 兼容环境变量（供本地 LLM-Judge scorer 消费）。"""
        env: dict[str, str] = {}
        if self.model:
            env.setdefault("OPENAI_MODEL", self.model)
        if self.base_url:
            env.setdefault("OPENAI_BASE_URL", self.base_url)
        if self.api_key:
            env.setdefault("OPENAI_API_KEY", self.api_key)
        return env


def _first(*values: str | None) -> str | None:
    for v in values:
        if v is not None and str(v).strip():
            return str(v).strip()
    return None


def resolve_llm_config(environ: dict[str, str] | None = None) -> LLMEvalConfig:
    """从环境变量解析评测 LLM 配置（可注入 dict 便于离线测试）。"""
    env = environ if environ is not None else os.environ
    model = _first(env.get("EVAL_LLM_MODEL"), env.get("OPENAI_MODEL")) or DEFAULT_JUDGE_MODEL
    embeddings_model = (
        _first(env.get("EVAL_EMBEDDINGS_MODEL"), env.get("OPENAI_EMBEDDINGS_MODEL")) or DEFAULT_EMBEDDINGS_MODEL
    )
    base_url = _first(env.get("EVAL_LLM_BASE_URL"), env.get("OPENAI_BASE_URL"))
    api_key = _first(env.get("EVAL_LLM_API_KEY"), env.get("OPENAI_API_KEY"))
    use_llm = env.get("EVAL_USE_LLM") == "1"
    return LLMEvalConfig(
        model=model,
        embeddings_model=embeddings_model,
        base_url=base_url,
        api_key=api_key,
        use_llm=use_llm,
    )


def is_llm_enabled(environ: dict[str, str] | None = None) -> bool:
    """便捷判定：是否启用真实 LLM-judge（与 eval/runner.py 约定一致）。"""
    env = environ if environ is not None else os.environ
    return env.get("EVAL_USE_LLM") == "1"


__all__ = [
    "DEFAULT_EMBEDDINGS_MODEL",
    "DEFAULT_JUDGE_MODEL",
    "LLMEvalConfig",
    "is_llm_enabled",
    "resolve_llm_config",
]