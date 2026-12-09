"""L2 样本分布数据漂移监控（实施方案第 4 期运维治理）。

统计当前 L2 评测集的维度分布与复杂度分布，写入本周快照
``eval/reports/distribution_<YYYY>-W<ww>.json``，并与最近一次非本周快照对比，
周环比变化超过阈值（默认 30%）的桶打印告警。仅监控告警，不阻塞 CI。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

from eval import EVAL_ROOT
from eval.loader import load_samples
from eval.project_metrics import PROJECT_METRIC_SLUGS, dimensions_of_tags

REPORTS_DIR = os.path.join(EVAL_ROOT, "reports")
SNAPSHOT_RE = re.compile(r"distribution_(\d{4})-W(\d{2})\.json$")


def _current_week() -> tuple[int, int]:
    iso = date.today().isocalendar()
    return iso[0], iso[1]


def _snapshot_path(year: int, week: int) -> str:
    return os.path.join(REPORTS_DIR, f"distribution_{year}-W{week:02d}.json")


def _collect_distribution() -> dict[str, dict[str, int]]:
    samples = load_samples(level="l2")
    dim_counts: dict[str, int] = {d: 0 for d in PROJECT_METRIC_SLUGS}
    complexity_counts: dict[str, int] = {}
    source_counts: dict[str, int] = {}
    for s in samples:
        for d in dimensions_of_tags(s.tags or []):
            dim_counts[d] = dim_counts.get(d, 0) + 1
        cx = next((t.split(":", 1)[1] for t in (s.tags or []) if t.startswith("complexity:")), "unknown")
        complexity_counts[cx] = complexity_counts.get(cx, 0) + 1
        src = next((t.split(":", 1)[1] for t in (s.tags or []) if t.startswith("source:")), "unknown")
        source_counts[src] = source_counts.get(src, 0) + 1
    return {
        "total": len(samples),
        "dimensions": dim_counts,
        "complexity": complexity_counts,
        "source": source_counts,
    }


def _list_snapshots() -> list[tuple[int, int, str]]:
    out: list[tuple[int, int, str]] = []
    for path in glob.glob(os.path.join(REPORTS_DIR, "distribution_*.json")):
        m = SNAPSHOT_RE.search(os.path.basename(path))
        if m:
            out.append((int(m.group(1)), int(m.group(2)), path))
    out.sort()
    return out


def _find_previous(year: int, week: int) -> dict | None:
    snaps = _list_snapshots()
    for y, w, path in reversed(snaps):
        if (y, w) < (year, week):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    return None


def _drift(current: dict[str, int], previous: dict[str, int], threshold: float) -> list[tuple[str, float]]:
    alerts: list[tuple[str, float]] = []
    keys = set(current) | set(previous)
    for k in sorted(keys):
        cur = current.get(k, 0)
        prev = previous.get(k, 0)
        if prev == 0:
            ratio = 1.0 if cur > 0 else 0.0
        else:
            ratio = abs(cur - prev) / prev
        if ratio > threshold:
            alerts.append((k, round(ratio, 4)))
    return alerts


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor L2 dataset distribution drift week over week")
    parser.add_argument("--threshold", type=float, default=0.3, help="drift alert threshold (default 0.3)")
    args = parser.parse_args()
    os.makedirs(REPORTS_DIR, exist_ok=True)
    year, week = _current_week()
    dist = _collect_distribution()
    dist["_week"] = f"{year}-W{week:02d}"
    with open(_snapshot_path(year, week), "w", encoding="utf-8") as f:
        json.dump(dist, f, ensure_ascii=False, indent=2)
    print(f"[drift] snapshot saved for {year}-W{week:02d}: total={dist['total']}")
    prev = _find_previous(year, week)
    if prev is None:
        print("[drift] no previous snapshot found; baseline established, skipping comparison")
        return 0
    print(f"[drift] comparing against previous snapshot (total={prev.get('total')})")
    any_alert = False
    for section in ("dimensions", "complexity", "source"):
        alerts = _drift(dist.get(section, {}), prev.get(section, {}), args.threshold)
        if alerts:
            any_alert = True
            print(f"[drift] ALERT {section} drift > {args.threshold}:")
            for key, ratio in alerts:
                cur = dist.get(section, {}).get(key, 0)
                pv = prev.get(section, {}).get(key, 0)
                print(f"    {key}: {pv} -> {cur} (change {ratio * 100:.1f}%)")
    if not any_alert:
        print("[drift] OK no distribution drift beyond threshold")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
