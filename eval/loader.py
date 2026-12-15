"""统一样本加载器。

递归扫描 ``eval/datasets/<level>/`` 下的所有 ``*.jsonl`` 文件，
支持按 level / tags / 来源目录过滤。不依赖任何外部服务，纯文件 IO。
"""

from __future__ import annotations

import glob
import json
import os
from collections.abc import Iterable

from eval import DATASETS_DIR

from .datasets.schema import LEVEL_L1, LEVEL_L2, LEVEL_L3, LEVELS, EvalSample, write_jsonl


def _iter_jsonl_files(root: str) -> Iterable[str]:
    yield from sorted(glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True))


def _iter_json_files(root: str) -> Iterable[str]:
    yield from sorted(glob.glob(os.path.join(root, "**", "*.json"), recursive=True))


def load_samples(
    level: str | None = None,
    tags: list[str] | None = None,
    datasets_dir: str | None = None,
) -> list[EvalSample]:
    base = datasets_dir or DATASETS_DIR
    required_tags = set(tags or [])
    out: list[EvalSample] = []

    levels = [level] if level else list(LEVELS)
    for lvl in levels:
        lvl_dir = os.path.join(base, lvl)
        if not os.path.isdir(lvl_dir):
            continue
        for path in _iter_jsonl_files(lvl_dir):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    sample = EvalSample.from_dict(data)
                    if required_tags and not required_tags.issubset(set(sample.tags)):
                        continue
                    out.append(sample)
    return out


def load_samples_from_path(path: str) -> list[EvalSample]:
    """加载任意路径下的样本：单个 ``.jsonl`` 文件或目录递归扫描。

    不按 level 过滤，用于 run_experiment 读取 gate_config 中配置的任意
    pr/merge/stress 数据集路径（文件或目录）。扫描逻辑复用 ``_iter_jsonl_files``。
    """
    files: list[str] = []
    if os.path.isfile(path):
        files = [path]
    elif os.path.isdir(path):
        files = list(_iter_jsonl_files(path))
    out: list[EvalSample] = []
    for fp in files:
        with open(fp, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                out.append(EvalSample.from_dict(data))
    return out


def load_all(datasets_dir: str | None = None) -> dict[str, list[EvalSample]]:
    return {lvl: load_samples(level=lvl, datasets_dir=datasets_dir) for lvl in LEVELS}


def load_trace_files(level: str = LEVEL_L1, datasets_dir: str | None = None) -> list[str]:
    base = datasets_dir or DATASETS_DIR
    lvl_dir = os.path.join(base, level)
    if not os.path.isdir(lvl_dir):
        return []
    return list(_iter_json_files(os.path.join(lvl_dir, "traces")))


def count_by_level(datasets_dir: str | None = None) -> dict[str, int]:
    return {lvl: len(load_samples(level=lvl, datasets_dir=datasets_dir)) for lvl in LEVELS}


__all__ = [
    "LEVELS",
    "LEVEL_L1",
    "LEVEL_L2",
    "LEVEL_L3",
    "EvalSample",
    "count_by_level",
    "load_all",
    "load_samples",
    "load_trace_files",
    "write_jsonl",
]
