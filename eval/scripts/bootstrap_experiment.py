#!/usr/bin/env python3
"""一键部署后填充 Langfuse「Experiments / Scores」栏目（无 LLM 依赖）。

背景（有依据）：
  * Langfuse v4 Experiments 栏目数据来自 ``dataset_runs``（pg）+ 实验 item 分数
    （clickhouse scores），只能通过 ``client.run_experiment`` 平台测量产生；
    项目此前从未在部署后自动跑过测量，导致 Experiments / Scores 栏目恒空。
  * 全量门禁（L1+L2+L3）的 L2 judge / L3 依赖 LLM gateway，部署时不可用会卡住；
    本脚本只跑 **L1 规则评测** 的平台测量：``offline_replay_task`` 回放 golden
    ``expected_output``（不调用真实 SUT / LLM），``evaluators`` 仅注入
    ``L1_EVALUATORS``（规则判定），因此无需 LLM 即可产生 1 个 experiment run
    + 一批 L1 scores，让 UI Experiments / Scores 栏目在首次部署后即有真实数据。

幂等 / 安全：
  * 每次运行产生一个新的 experiment run（run_name 带时间戳），不覆盖历史；
  * langfuse 未配置（缺 key）或平台不可达时静默跳过，绝不阻断部署；
  * 样本数可由环境变量 ``BOOTSTRAP_EXPERIMENT_SAMPLES`` 限制（默认 100），
    避免全量 2274 条拖慢部署。

用法：
  BOOTSTRAP_EXPERIMENT_SAMPLES=50 python eval/scripts/bootstrap_experiment.py
"""
from __future__ import annotations

import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in ("evaluation/src", "engine/src"):
    _pth = os.path.join(PROJECT_ROOT, _p)
    if _pth not in sys.path:
        sys.path.insert(0, _pth)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from agentportcore.evaluation import langfuse_client  # noqa: E402
from eval.l1_gate import L1_EVALUATORS, aggregate_l1_score  # noqa: E402
from eval.scripts.run_experiment import (  # noqa: E402
    load_config,
    resolve_dataset_path,
    run_platform_measurement,
    to_v4_items,
)

DEFAULT_SAMPLES = 100


def main() -> int:
    if not langfuse_client.langfuse_configured():
        print("[warn] langfuse 未配置（缺 PUBLIC/SECRET KEY），跳过 bootstrap experiment")
        return 0

    n = int(os.environ.get("BOOTSTRAP_EXPERIMENT_SAMPLES", str(DEFAULT_SAMPLES)))
    config = load_config()
    # gate_config.datasets.pr 映射到 eval/datasets/l1（L1 规则评测全集，无需 LLM）
    dataset_path = resolve_dataset_path(config, "pr")
    items = to_v4_items(dataset_path)
    if not items:
        print(f"[warn] L1 数据集为空 ({dataset_path})，跳过 bootstrap experiment")
        return 0

    taken = items[:n]
    run_name = f"bootstrap-l1-{time.strftime('%Y%m%d-%H%M%S')}"
    print(
        f"[info] bootstrap experiment: L1 子集 {len(taken)}/{len(items)} 条, "
        f"run_name={run_name}（仅 L1 规则评测，无 LLM 依赖）"
    )

    ok, result, err = run_platform_measurement(
        config,
        taken,
        run_name=run_name,
        evaluators=list(L1_EVALUATORS),
        run_evaluators=[aggregate_l1_score],
    )
    if not ok:
        print(f"[warn] bootstrap experiment 平台测量失败（不阻断部署）: {err}")
        return 0

    url = getattr(result, "experiment_url", None)
    n_items = len(getattr(result, "item_results", []) or [])
    print(f"[ok] bootstrap experiment 完成: items={n_items}, url={url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())