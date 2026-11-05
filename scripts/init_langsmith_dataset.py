"""LangSmith baseline Dataset 初始化脚本 — 实施方案6.4.

创建 agentportcore-baseline-v1 Dataset, 包含 12 个 L1-L4 任务.
首次运行: LANGSMITH_API_KEY=xxx python scripts/init_langsmith_dataset.py

后续 regression_eval.py 会自动引用此 Dataset 做 Engine 自动回归.
"""
from __future__ import annotations

import logging
import os
import sys

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

BASELINE_TASKS = [
    {
        "input": "查询今天北京的天气",
        "expected": "调用 weather 工具, 返回温度/湿度/风力/降水概率",
        "complexity": "L1",
    },
    {
        "input": "帮我写一个 Python 的二分查找函数",
        "expected": "返回完整的 binary_search 函数 + doctest + 时间复杂度分析",
        "complexity": "L1",
    },
    {
        "input": "对比一下 Redis 和 Memcached 的优缺点, 场景分别是缓存和会话存储",
        "expected": "输出 Redis vs Memcached 对比表格 + 推荐方案",
        "complexity": "L2",
    },
    {
        "input": "设计一个电商订单系统的数据库 schema, 要求支持分库分表, 订单状态机, 幂等性",
        "expected": "输出完整 schema + 状态机图 + 分表策略",
        "complexity": "L2",
    },
    {
        "input": "帮我 review 一下这段代码: def fibonacci(n): return fibonacci(n-1) + fibonacci(n-2). 给出优化方案和测试用例",
        "expected": "识别 O(2^n) 递归问题 + DP/memoization 优化 + 边界测试",
        "complexity": "L3",
    },
    {
        "input": "用 LangGraph 实现一个多Agent协作的代码审查流水线: 路由Agent分发 → 安全Agent → 性能Agent → 风格Agent → 汇总Agent",
        "expected": "Graph 定义 + 节点实现 + Send 并行 + Command.PARENT handoff",
        "complexity": "L4",
    },
    {
        "input": "解释 CAP 定理, 然后对比 ZooKeeper / etcd / Consul 在一致性上的取舍",
        "expected": "CAP 三选二 + 各 CP/AP 定位 + 适用场景",
        "complexity": "L2",
    },
    {
        "input": "给我一份 k8s 生产部署清单, 包含 RollingUpdate / HPA / 探针 / 资源限制 / PodDisruptionBudget",
        "expected": "完整 manifests + 最佳实践 + 反模式警告",
        "complexity": "L3",
    },
    {
        "input": "实现一个 Prometheus + Grafana 监控方案, 覆盖 QPS / P99 / 错误率 / 资源利用率四个黄金指标",
        "expected": "scrape config + recording rules + alert rules + dashboard JSON",
        "complexity": "L3",
    },
    {
        "input": "用 asyncio 实现一个限流令牌桶, 支持 burst 和 refill, 并给个 aiohttp 中间件集成示例",
        "expected": "TokenBucket 实现 + 单元测试 + aiohttp middleware",
        "complexity": "L2",
    },
    {
        "input": "设计一个消息队列死信队列处理方案, 包含自动重试 + 人工介入 + 归档",
        "expected": "DLQ 架构 + 重试策略 + 监控告警 + 运营流程",
        "complexity": "L4",
    },
    {
        "input": "用 PostgreSQL + redis 实现二级缓存, 包含 PG→Redis Pub/Sub 失效 + 缓存穿透/击穿/雪崩防护",
        "expected": "pub/sub 触发器 + 布隆过滤器 + 互斥锁 + 随机过期",
        "complexity": "L4",
    },
]


def init_dataset() -> bool:
    try:
        from langsmith import Client
    except ImportError as exc:
        logger.warning(f"langsmith not installed, dataset init skipped: {exc}")
        logger.info("pip install langsmith && export LANGSMITH_API_KEY=xxx")
        return False

    api_key = os.environ.get("LANGSMITH_API_KEY")
    if not api_key:
        logger.warning("LANGSMITH_API_KEY not set, dataset init skipped")
        return False

    client = Client()
    ds_name = "agentportcore-baseline-v1"

    try:
        datasets = list(client.list_datasets(dataset_name=ds_name))
        if datasets:
            ds = datasets[0]
            logger.info(f"Dataset '{ds_name}' already exists (id={ds.id}), updating...")
        else:
            ds = client.create_dataset(
                dataset_name=ds_name,
                description="AgentPortCore baseline v1: 12 tasks L1-L4 complexity coverage",
            )
            logger.info(f"Created dataset '{ds_name}' (id={ds.id})")

        existing_inputs = set()
        for ex in client.list_examples(dataset_id=ds.id):
            existing_inputs.add(str(ex.inputs))

        new_count = 0
        for task in BASELINE_TASKS:
            if str({"message": task["input"]}) in existing_inputs:
                continue
            client.create_example(
                inputs={"message": task["input"], "complexity": task["complexity"]},
                outputs={"expected": task["expected"]},
                dataset_id=ds.id,
            )
            new_count += 1

        logger.info(f"Dataset '{ds_name}' updated: +{new_count}/{len(BASELINE_TASKS)} examples")
        return True
    except Exception as exc:
        logger.error(f"Dataset init failed: {exc}")
        return False


if __name__ == "__main__":
    ok = init_dataset()
    sys.exit(0 if ok else 1)