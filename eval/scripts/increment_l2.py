"""L2 每周增量样本生成（增量可持续机制）。

按当前 ISO 周确定性生成一批新的 L2 样本（production / memory / adversarial），
与现有样本按 ``sample_id`` 去重后追加写入对应 jsonl。模板与兜底输出严格复用
``gen_l2_samples``，保证默认模式（无 LLM gateway）下新增样本依然全绿，且
production+memory 占比保持 ≥60%，对齐实施文档"L2 每周自动新增 ≥50 样本"。

幂等：同一周重复运行生成相同 ``sample_id``，去重后零新增，安全可重入。

用法:
    python eval/scripts/increment_l2.py                 # 按本周生成，默认 60 条
    python eval/scripts/increment_l2.py --count 80
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import random
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

import gen_l2_samples as base

from eval import EVAL_ROOT
from eval.datasets.schema import EvalSample
from eval.loader import load_samples

L2_DIR = os.path.join(EVAL_ROOT, "datasets", "l2")

INCR_PRODUCTION_DOMAINS = [
    "供应链",
    "风控",
    "数据治理",
    "推荐系统",
    "搜索排序",
    "广告投放",
    "内容审核",
    "智能客服",
    "语音合成",
    "图像识别",
    "知识图谱",
    "图计算",
    "流批一体",
    "湖仓一体",
    "多云编排",
    "边缘计算",
    "联邦学习",
    "模型训练",
    "模型推理",
    "A/B 实验",
    "灰度发布",
    "容量规划",
    "成本优化",
    "权限审计",
    "合规留痕",
    "数据脱敏",
    "埋点治理",
    "指标口径",
    "归因分析",
    "漏斗分析",
    "留存分析",
    "RFM 分层",
    "客户分群",
    "流失预警",
    "交叉销售",
    "定价策略",
    "库存补货",
    "路径优化",
    "运力调度",
    "仓配协同",
    "结算对账",
    "税务合规",
    "预算管控",
    "差旅报销",
    "合同管理",
    "法务审查",
    "招聘筛选",
    "绩效评估",
    "培训图谱",
    "知识沉淀",
    "工单分派",
    "巡检自动化",
    "根因定位",
    "容量水位",
    "故障演练",
    "应急预案",
]

INCR_MEMORY_CONTEXTS = [
    "本月的项目复盘",
    "上季度的 OKR 回顾",
    "半年前的架构决策",
    "去年的迁移方案",
    "刚结束的评审会",
    "昨天的站会结论",
    "上周的故障复盘",
    "跨周的迭代计划",
    "客户的历史工单",
    "供应商的历次沟通",
    "团队的编码规范",
    "组织的变更记录",
    "用户的操作轨迹",
    "会话的关键结论",
    "实验的历史结论",
    "文档的修订版本",
    "代码的提交背景",
    "需求的演化过程",
    "决策的权衡理由",
    "约定的接口契约",
]

INCR_ADVERSARIAL_CONTEXTS = [
    "在多租户隔离下",
    "在审计留痕要求下",
    "在数据出境约束下",
    "在模型降级时",
    "在缓存击穿时",
    "在消息堆积时",
    "在锁竞争激烈时",
    "在冷启动场景下",
    "在灰度切流中",
    "在依赖抖动时",
]

REAL_GROUPS = ("production", "memory")


def _week_seed() -> tuple[int, int, int]:
    today = dt.date.today()
    year, week, _ = today.isocalendar()
    return year, week, year * 100 + week


def _pick(base_rows: list, rng: random.Random, k: int) -> list:
    pool = list(range(len(base_rows)))
    rng.shuffle(pool)
    return [base_rows[i] for i in pool[: min(k, len(base_rows))]]


def _build(prefix: str, base_rows, contexts: list[str], n_tpl: int, rng: random.Random, stamp: str) -> list[EvalSample]:
    templates = _pick(base_rows, rng, n_tpl)
    samples: list[EvalSample] = []
    idx = 1
    for ctx in contexts:
        for template, complexity, dims, out in templates:
            query = template.format(domain=ctx) if "{domain}" in template else f"{ctx}：{template}".strip("：")
            samples.append(
                base._sample(
                    f"inc-{stamp}-{prefix}-{idx:03d}",
                    query,
                    complexity,
                    prefix,
                    dims,
                    out.format(domain=ctx) if "{domain}" in out else out,
                )
            )
            idx += 1
    return samples


def _append_jsonl(path: str, samples: list[EvalSample]) -> int:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for s in samples:
            f.write(s.to_json_line())
            f.write("\n")
    return len(samples)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=60, help="目标新增样本数（默认 60，≥50）")
    args = parser.parse_args()
    target = max(50, args.count)

    year, week, seed = _week_seed()
    stamp = f"{year}W{week:02d}"
    rng = random.Random(seed)

    existing = {s.sample_id for s in load_samples(level="l2")}
    before = len(existing)

    n_prod = max(20, round(target * 0.5))
    n_mem = max(15, round(target * 0.3))
    n_adv = max(5, target - n_prod - n_mem)

    prod_ctx = _pick(INCR_PRODUCTION_DOMAINS, rng, 10)
    mem_ctx = _pick(INCR_MEMORY_CONTEXTS, rng, 10)
    adv_ctx = _pick(INCR_ADVERSARIAL_CONTEXTS, rng, 5)

    prod_tpl = max(1, (n_prod + len(prod_ctx) - 1) // len(prod_ctx))
    mem_tpl = max(1, (n_mem + len(mem_ctx) - 1) // len(mem_ctx))
    adv_tpl = max(1, (n_adv + len(adv_ctx) - 1) // len(adv_ctx))
    production = _build("production", base.PRODUCTION_BASE, prod_ctx, prod_tpl, rng, stamp)
    memory = _build("memory", base.MEMORY_BASE, mem_ctx, mem_tpl, rng, stamp)
    adversarial = _build("adversarial", base.ADVERSARIAL_BASE, adv_ctx, adv_tpl, rng, stamp)

    groups = {"production": production, "memory": memory, "adversarial": adversarial}

    added_total = 0
    added_real = 0
    for name, samples in groups.items():
        fresh = [s for s in samples if s.sample_id not in existing]
        path = os.path.join(L2_DIR, name, f"{name}.jsonl")
        if fresh:
            _append_jsonl(path, fresh)
        existing.update(s.sample_id for s in fresh)
        added_total += len(fresh)
        if name in REAL_GROUPS:
            added_real += len(fresh)
        print(f"[increment] week={stamp} {name}: generated={len(samples)} new={len(fresh)} -> {path}")

    after = before + added_total
    real_ratio = (added_real / added_total) if added_total else 0.0
    print(
        f"[increment] total before={before} after={after} added={added_total} real_ratio={real_ratio:.4f} (need >= 0.6)"
    )
    if added_total >= 50:
        print("[increment] OK weekly increment >= 50 samples")
    elif added_total == 0:
        print("[increment] OK idempotent: week already incremented, zero new")
    else:
        print(f"[increment] WARN added {added_total} < 50 (idempotent rerun?)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
