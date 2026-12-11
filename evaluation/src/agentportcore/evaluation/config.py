"""评测 harness 的 LLM / embeddings 配置解析（单一事实来源）。

对齐实施方案 §7 风险 #3「LLM-judge 端点指向项目已有 llm_gateway，避免新增外部依赖」：
DeepEval / Ragas 原生消费 OpenAI 兼容环境变量（``OPENAI_API_KEY`` /
``OPENAI_BASE_URL`` / ``OPENAI_MODEL``），本模块仅做显式覆盖与可用性判定，
不引入新的配置体系。

解析优先级（后者覆盖前者）：
- ``EVAL_LLM_MODEL`` > ``OPENAI_MODEL`` > provider fallback 默认模型 > 默认 ``gpt-4o-mini``
- ``EVAL_EMBEDDINGS_MODEL`` > ``OPENAI_EMBEDDINGS_MODEL`` > 默认 ``text-embedding-3-small``
- ``EVAL_LLM_BASE_URL`` > ``OPENAI_BASE_URL`` > provider fallback 默认端点
- ``EVAL_LLM_API_KEY`` > ``OPENAI_API_KEY`` > provider fallback 专属 key（``DASHSCOPE_API_KEY`` / ``DEEPSEEK_API_KEY``）

Provider fallback（代码桥接）：当评测侧未显式配置任何 ``EVAL_LLM_*`` / ``OPENAI_*`` 端点时，
自动复用项目主链路的 provider 专属变量（与 ``engine/config/settings.py`` 的
``_default_llm_providers`` 事实对齐，不引入对 engine 包的依赖），避免双份密钥维护与
"主链路可用但评测降级"的认知落差；显式配置始终优先，fallback 仅作兜底。
仅收录 OpenAI 兼容协议的 provider（anthropic 非兼容协议不收录）。

默认（无 ``EVAL_USE_LLM=1`` 且无端点配置）下 ``available()`` 为 False，
离线门禁（``eval/scripts/run_experiment.py`` 直调各层 ``l1_gate`` / ``l2_judge`` / ``l3_gate``）走确定性规则兜底，保证零外部依赖全绿。
本模块纯标准库，可离线导入与测试。
"""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_JUDGE_MODEL = "gpt-4o-mini"
DEFAULT_EMBEDDINGS_MODEL = "text-embedding-3-small"

# OpenAI 兼容协议的 provider 专属变量 → (默认 base_url, 默认 model)。
# 与 engine/config/settings.py::_default_llm_providers 保持事实对齐（D-2 同源），
# 供 resolve_llm_config 在评测侧未显式配置端点时作 fallback 兜底。
_PROVIDER_FALLBACK: tuple[tuple[str, str, str], ...] = (
    # (api_key_env, default_base_url, default_model)
    ("DASHSCOPE_API_KEY", "https://dashscope.aliyuncs.com/compatible-mode/v1", "deepseek-v4.1-flash"),
    ("DEEPSEEK_API_KEY", "https://api.deepseek.com", "deepseek-chat"),
)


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
    model = _first(env.get("EVAL_LLM_MODEL"), env.get("OPENAI_MODEL"))
    embeddings_model = (
        _first(env.get("EVAL_EMBEDDINGS_MODEL"), env.get("OPENAI_EMBEDDINGS_MODEL")) or DEFAULT_EMBEDDINGS_MODEL
    )
    base_url = _first(env.get("EVAL_LLM_BASE_URL"), env.get("OPENAI_BASE_URL"))
    api_key = _first(env.get("EVAL_LLM_API_KEY"), env.get("OPENAI_API_KEY"))
    use_llm = env.get("EVAL_USE_LLM") == "1"

    # 代码桥接：评测侧未显式配置 key 与 base_url 时，fallback 到项目主链路 provider 专属变量。
    # 显式配置（EVAL_LLM_* / OPENAI_*）任一存在即跳过，确保优先级与既有语义不变。
    if not api_key and not base_url:
        for key_env, fb_base_url, fb_model in _PROVIDER_FALLBACK:
            fb_key = _first(env.get(key_env))
            if fb_key:
                api_key = fb_key
                base_url = fb_base_url
                if not model:
                    model = fb_model
                break

    model = model or DEFAULT_JUDGE_MODEL
    return LLMEvalConfig(
        model=model,
        embeddings_model=embeddings_model,
        base_url=base_url,
        api_key=api_key,
        use_llm=use_llm,
    )


def is_llm_enabled(environ: dict[str, str] | None = None) -> bool:
    """便捷判定：是否启用真实 LLM-judge（与 run_experiment / l2_judge 约定一致：仅 ``EVAL_USE_LLM=1`` 时启用）。"""
    env = environ if environ is not None else os.environ
    return env.get("EVAL_USE_LLM") == "1"


__all__ = [
    "DEFAULT_EMBEDDINGS_MODEL",
    "DEFAULT_JUDGE_MODEL",
    "LLMEvalConfig",
    "is_llm_enabled",
    "resolve_llm_config",
]