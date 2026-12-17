#!/usr/bin/env python3
"""幂等确保 Langfuse Human Annotation 队列存在（UI「Human annotation」栏目）。

背景（有依据）：
  * 评测流水线 ``eval/hitl.py`` 的 ``auto_enqueue`` 仅按名解析队列 id
    （``resolve_queue_id`` → ``find_annotation_queue_id``），**不会主动创建队列**；
    若部署后队列为空，L2 低分 / 高风险样本入队会直接返回
    ``annotation queue not found``，UI Human annotation 栏目恒空，HITL 回流链路断裂。
  * Langfuse v4 的 annotation queue 必须绑定一组 score_config（人工评审时填写的分数字段），
    这里绑定 L2 judge 的全量维度（``LLM_JUDGE_DIMENSIONS``），让人工标注分与自动
    LLM-judge 分同口径对齐。

幂等可重入：已存在同名队列直接复用，不重复创建；score_config 亦幂等。
langfuse 未配置（缺 key）时静默跳过，绝不阻断部署。

用法：
  python eval/scripts/ensure_annotation_queues.py
"""
from __future__ import annotations

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in ("evaluation/src", "engine/src"):
    _pth = os.path.join(PROJECT_ROOT, _p)
    if _pth not in sys.path:
        sys.path.insert(0, _pth)

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from agentportcore.evaluation import langfuse_client  # noqa: E402
from agentportcore.evaluation.scorers.llm_judge import LLM_JUDGE_DIMENSIONS  # noqa: E402

CONFIG_PATH = os.path.join(PROJECT_ROOT, "eval", "gate_config.yaml")
DEFAULT_QUEUE_NAME = "AgentPortCore"
QUEUE_DESC = (
    "AgentPortCore 人工标注队列：L2 低分 / 高风险样本人工复核"
    "（由评测流水线 hitl.auto_enqueue 自动入队，sync_hitl.py 回流回写本地 jsonl）"
)


def _load_queue_name() -> str:
    try:
        import yaml

        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        hitl = cfg.get("hitl") or {}
        return hitl.get("queue_name") or DEFAULT_QUEUE_NAME
    except Exception:
        return DEFAULT_QUEUE_NAME


def main() -> int:
    name = _load_queue_name()
    score_names = list(LLM_JUDGE_DIMENSIONS)

    if not langfuse_client.langfuse_configured():
        print(
            "[warn] langfuse 未配置（LANGFUSE_PUBLIC_KEY/SECRET_KEY 缺失），"
            "跳过 annotation queue 创建"
        )
        return 0

    existing = langfuse_client.find_annotation_queue_id(name)
    if existing:
        print(f"[skip] annotation queue '{name}' 已存在 (id={existing})")
        return 0

    qid = langfuse_client.ensure_annotation_queue(
        name, score_names, description=QUEUE_DESC
    )
    if qid:
        print(
            f"[ok] annotation queue '{name}' -> {qid} "
            f"(绑定 {len(score_names)} 个维度 score_config: {', '.join(score_names)})"
        )
        return 0
    print(f"[err] annotation queue '{name}' 创建失败")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())