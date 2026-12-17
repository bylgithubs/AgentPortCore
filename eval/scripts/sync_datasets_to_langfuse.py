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

幂等可重入（与 ``eval/scripts/`` 其它脚本一致）：
  * 按 name 复用 dataset、按 id 复用 item；
  * 同步前拉取活跃项做内容哈希比对，未变更的 item 跳过 create，避免重复写入产生冗余历史版本；
  * 仅在显式 ``--prune-stale`` 时删除 Langfuse 中已不在本地的孤儿 item（默认不删，避免误删 UI 手动添加项）。

用法：
  python eval/scripts/sync_datasets_to_langfuse.py                  # 全量（l1+l2+l3）
  python eval/scripts/sync_datasets_to_langfuse.py --level l2       # 仅同步指定 level
  python eval/scripts/sync_datasets_to_langfuse.py --dry-run        # 只统计不上传
  python eval/scripts/sync_datasets_to_langfuse.py --prune-stale    # 同步并清理孤儿 item
"""

from __future__ import annotations

import argparse
import hashlib
import json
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

# 不参与变更检测哈希的 metadata 键：均为生成/写入时注入的易失时间戳，
# 每次加载或重生成 jsonl 都会刷新，若纳入哈希会导致全部样本被误判为"已变更"。
_VOLATILE_META_KEYS = frozenset({"created_at", "updated_at", "generated_at"})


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


def _normalize(obj: Any) -> Any:
    """规范化内容，使本地与 Langfuse 回读的等价内容哈希一致。

    Langfuse 服务端存储归一化会造成两类伪差异：
      * 整数值浮点（如 ``1.0``）被序列化为整数（``1``）；
      * 高精度浮点（如 ``created_at`` 时间戳 ``1795632538.4269319``）超出
        Postgres ``double precision`` 精度，回读后被四舍五入。
    这里把整值浮点转回 int、其余浮点 round 到 6 位小数（微秒精度，覆盖时间戳
    与评分），并递归处理 dict/list、键统一为 str，消除回读漂移。
    """
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        return int(obj) if obj.is_integer() else round(obj, 6)
    if isinstance(obj, dict):
        return {str(k): _normalize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_normalize(v) for v in obj]
    return obj


def _stable_hash(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(_normalize(obj), sort_keys=True, default=str, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _hashable_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """返回用于哈希比对的 metadata（剔除易失时间戳键）。"""
    return {k: v for k, v in (metadata or {}).items() if k not in _VOLATILE_META_KEYS}


def _content_hash(sample: EvalSample, source_file: str) -> str:
    """本地样本将写入 Langfuse 的内容哈希，用于判断 item 是否已变化。"""
    return _stable_hash(
        {
            "input": _build_input(sample),
            "expected_output": sample.expected if sample.expected else None,
            "metadata": _hashable_metadata(_build_metadata(sample, source_file)),
        }
    )


def _remote_item_hash(item: dict[str, Any]) -> str:
    """远程已存储 item 的内容哈希，与 ``_content_hash`` 同构以便比对。"""
    return _stable_hash(
        {
            "input": item.get("input"),
            "expected_output": item.get("expected_output"),
            "metadata": _hashable_metadata(item.get("metadata") or {}),
        }
    )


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


def sync_level(level: str, *, dry_run: bool = False, prune_stale: bool = False) -> tuple[int, int, int]:
    """同步一个 level 的数据集，返回 (created, skipped, pruned)。"""
    base = os.path.join(EVAL_ROOT, "datasets", level)
    if not os.path.isdir(base):
        print(f"[skip] {level}: 目录不存在 {base}")
        return 0, 0, 0
    samples = load_samples(level=level)
    if not samples:
        print(f"[skip] {level}: 无样本")
        return 0, 0, 0
    source_files = _trace_source_files(base)
    dataset_name = _dataset_name(level)
    if dry_run:
        print(f"[dry-run] {dataset_name}: {len(samples)} 条样本（不上传）")
        return len(samples), 0, 0
    dataset_id = langfuse_client.ensure_dataset(
        dataset_name,
        description=f"AgentPortCore {level.upper()} 评测集（本地 eval/datasets/{level} 同步，幂等 upsert）",
        metadata={"level": level, "source": "eval/datasets", "project": "agentportcore"},
    )
    if not dataset_id:
        print(f"[fail] {dataset_name}: 无法创建/获取 dataset（Langfuse 未配置或不可达）")
        return len(samples), 0, 0
    existing = {
        it["id"]: it
        for it in langfuse_client.list_dataset_items(dataset_name, limit=100)
        if it.get("id")
    }
    existing_hashes = {iid: _remote_item_hash(it) for iid, it in existing.items()}
    local_ids: set[str] = set()
    created = 0
    skipped = 0
    for i, s in enumerate(samples, 1):
        src = source_files.get(s.sample_id, f"eval/datasets/{level}")
        iid = _item_id(level, s)
        local_ids.add(iid)
        if existing_hashes.get(iid) == _content_hash(s, src):
            skipped += 1
            continue
        ok = langfuse_client.upsert_dataset_item(
            dataset_name,
            item_id=iid,
            input=_build_input(s),
            expected_output=s.expected if s.expected else None,
            metadata=_build_metadata(s, src),
            source_trace_id=(s.metadata or {}).get("trace_id"),
        )
        if ok:
            created += 1
        if i % 200 == 0 or i == len(samples):
            print(f"  {dataset_name}: {i}/{len(samples)} (created={created}, skipped={skipped})")
    pruned = 0
    if prune_stale:
        stale_ids = [iid for iid in existing if iid not in local_ids]
        for iid in stale_ids:
            if langfuse_client.delete_dataset_item(iid):
                pruned += 1
        if stale_ids:
            print(f"  {dataset_name}: 清理孤儿项 {pruned}/{len(stale_ids)}")
    print(
        f"[done] {dataset_name}: created={created} skipped={skipped} pruned={pruned} "
        f"(dataset_id={dataset_id})"
    )
    return created, skipped, pruned


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步本地评测数据集到 Langfuse Datasets")
    parser.add_argument("--level", choices=list(LEVELS), default=None, help="仅同步指定 level，默认全量")
    parser.add_argument("--dry-run", action="store_true", help="只统计样本数，不上传")
    parser.add_argument(
        "--prune-stale",
        action="store_true",
        help="删除 Langfuse 中已不在本地数据集的孤儿 item（默认关闭，避免误删 UI 手动添加项）",
    )
    args = parser.parse_args(argv)

    if not langfuse_client.langfuse_configured():
        print("[error] Langfuse 未配置：缺少 LANGFUSE_PUBLIC_KEY/SECRET_KEY/BASE_URL 环境变量", file=sys.stderr)
        return 2

    levels = [args.level] if args.level else list(LEVELS)
    grand_created = grand_skipped = grand_pruned = 0
    for lvl in levels:
        c, s, p = sync_level(lvl, dry_run=args.dry_run, prune_stale=args.prune_stale)
        grand_created += c
        grand_skipped += s
        grand_pruned += p
    print(f"\n=== 汇总：created={grand_created} skipped={grand_skipped} pruned={grand_pruned} levels={levels} ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())