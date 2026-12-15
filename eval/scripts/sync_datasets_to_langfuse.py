"""把本地评测数据集（``eval/datasets/{l1,l2,l3}``）注册为 Langfuse 托管数据集。

背景（有依据）：
  * Langfuse SDK v5 ``run_experiment(data=dict_items)`` 使用 ``LocalExperimentItem``
    （内存数据），**不会**注册 Langfuse 托管数据集——只有传入 ``DatasetItem`` 或
    配置 ``dataset_name`` 才会填充 ``experiment_dataset_id``（见 SDK
    ``langfuse/_client/client.py`` 取 dataset_id 的逻辑与 ``experiment.py`` 文档）。
  * 项目 ``run_experiment.py`` 直传本地 dict，导致 Langfuse **Datasets 栏目恒为空**、
    experiments 不关联版本化数据集、worker 的 experiment backfill 找不到 dataset run items。
  * 本脚本把 ``eval/datasets`` 下各 level 的 jsonl 幂等注册到 Langfuse（按 name 复用
    dataset、按 id upsert item），接通 Datasets 栏目，并让后续 experiment 可关联数据集。

幂等可重入（与 ``eval/scripts/`` 其它脚本一致）：重跑不会产生重复 dataset / item。

用法：
  python eval/scripts/sync_datasets_to_langfuse.py                  # 全量（l1+l2+l3）
  python eval/scripts/sync_datasets_to_langfuse.py --level l2       # 仅同步指定 level
  python eval/scripts/sync_datasets_to_langfuse.py --dry-run        # 只统计不上传
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dotenv import load_dotenv

load_dotenv()

from eval import EVAL_ROOT
from eval.datasets.schema import LEVELS, EvalSample
from eval.loader import load_samples

from agentportcore.evaluation import langfuse_client


DATASET_PREFIX = "agentportcore-eval"
MAX_ITEM_ID = 255


def _dataset_name(level: str) -> str:
    return f"{DATASET_PREFIX}-{level}"


def _item_id(level: str, sample: EvalSample) -> str:
    raw = f"{DATASET_PREFIX}-{level}-{sample.sample_id}"
    return raw[:MAX_ITEM_ID]


def _build_input(sample: EvalSample) -> Any:
    if sample.query:
        return sample.query
    return sample.input_payload if sample.input_payload else sample.sample_id


def _build_metadata(sample: EvalSample, source_file: str) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "sample_id": sample.sample_id,
        "level": sample.level,
        "tags": list(sample.tags),
        "criteria": list(sample.criteria),
        "threshold": sample.threshold,
        "source_file": source_file,
    }
    if sample.metadata:
        for k, v in sample.metadata.items():
            meta.setdefault(k, v)
    return meta


def _trace_source_files(base: str) -> dict[str, str]:
    """记录每个 sample_id 首次出现的源文件，用于 metadata 溯源。"""
    import glob
    import json

    mapping: dict[str, str] = {}
    for path in sorted(glob.glob(os.path.join(base, "**", "*.jsonl"), recursive=True)):
        rel = os.path.relpath(path, EVAL_ROOT)
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        sid = str(json.loads(line).get("sample_id") or "")
                    except json.JSONDecodeError:
                        continue
                    if sid and sid not in mapping:
                        mapping[sid] = rel
        except OSError:
            continue
    return mapping


def sync_level(level: str, *, dry_run: bool = False) -> tuple[int, int]:
    base = os.path.join(EVAL_ROOT, "datasets", level)
    if not os.path.isdir(base):
        print(f"[skip] {level}: 目录不存在 {base}")
        return 0, 0
    samples = load_samples(level=level)
    if not samples:
        print(f"[skip] {level}: 无样本")
        return 0, 0
    source_files = _trace_source_files(base)
    dataset_name = _dataset_name(level)
    ok_total = 0
    if dry_run:
        print(f"[dry-run] {dataset_name}: {len(samples)} 条样本（不上传）")
        return len(samples), 0
    dataset_id = langfuse_client.ensure_dataset(
        dataset_name,
        description=f"AgentPortCore {level.upper()} 评测集（本地 eval/datasets/{level} 同步，幂等 upsert）",
        metadata={"level": level, "source": "eval/datasets", "project": "agentportcore"},
    )
    if not dataset_id:
        print(f"[fail] {dataset_name}: 无法创建/获取 dataset（Langfuse 未配置或不可达）")
        return len(samples), 0
    for i, s in enumerate(samples, 1):
        src = source_files.get(s.sample_id, f"eval/datasets/{level}")
        ok = langfuse_client.upsert_dataset_item(
            dataset_name,
            item_id=_item_id(level, s),
            input=_build_input(s),
            expected_output=s.expected if s.expected else None,
            metadata=_build_metadata(s, src),
            source_trace_id=(s.metadata or {}).get("trace_id"),
        )
        if ok:
            ok_total += 1
        if i % 200 == 0 or i == len(samples):
            print(f"  {dataset_name}: {i}/{len(samples)} (ok={ok_total})")
    print(f"[done] {dataset_name}: 上传 {ok_total}/{len(samples)} 条 (dataset_id={dataset_id})")
    return len(samples), ok_total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步本地评测数据集到 Langfuse Datasets")
    parser.add_argument("--level", choices=list(LEVELS), default=None, help="仅同步指定 level，默认全量")
    parser.add_argument("--dry-run", action="store_true", help="只统计样本数，不上传")
    args = parser.parse_args(argv)

    if not langfuse_client.langfuse_configured():
        print("[error] Langfuse 未配置：缺少 LANGFUSE_PUBLIC_KEY/SECRET_KEY/BASE_URL 环境变量", file=sys.stderr)
        return 2

    levels = [args.level] if args.level else list(LEVELS)
    grand_samples = grand_ok = 0
    for lvl in levels:
        n, ok = sync_level(lvl, dry_run=args.dry_run)
        grand_samples += n
        grand_ok += ok
    print(f"\n=== 汇总：{grand_samples} 条样本，成功写入 {grand_ok} 条，levels={levels} ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())