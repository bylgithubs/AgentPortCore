# AgentPortCore 独有功能文档

> 本文件记录 AgentPortCore 相对于 AgentOrch 的差异化独有功能。
> AgentOrch 侧重单体全栈 + 插件式 Tool；AgentPortCore 侧重分布式调度 + DAG 编排 + 零额外依赖。

---

## 1. CAS Lease 分布式抢占

### 问题

AgentOrch 是单节点 asyncio 调度器，所有 Run 在一个进程内执行。当需要横向扩展时，无法避免多 worker 重复消费同一个 Run。

### 解决方案

利用 PostgreSQL 原子 UPDATE 实现分布式互斥：

```sql
UPDATE run
SET status = 'running',
    lease_expires_at = NOW() + INTERVAL '30 seconds',
    owner_worker_id = $worker_id
WHERE id = $run_id AND status = 'queued'
```

**受影响行数 = 1** → 抢占成功，worker 开始执行
**受影响行数 = 0** → 被其他 worker 抢先，跳过

### 续约与过期

```python
async def extend_lease(run_id: str, owner_id: str) -> bool:
    result = await conn.execute(
        """
        UPDATE run
        SET lease_expires_at = NOW() + INTERVAL '30 seconds'
        WHERE id = $1 AND owner_worker_id = $2 AND status = 'running'
    """,
        run_id,
        owner_id,
    )
    return result == "UPDATE 1"
```

### 与 Redis SETNX 对比

| 维度 | CAS Lease (PG) | Redis SETNX |
|------|----------------|-------------|
| 额外依赖 | 无（PG 已存在） | 需要独立 Redis |
| 数据一致性 | Run 状态 + Lease 原子 | 跨系统最终一致 |
| 网络跳数 | 1 | 2（PG + Redis） |
| 运维复杂度 | 低 | 中 |

---

## 2. DAG Wave 并行执行

### 问题

AgentOrch 采用 Agent-Flow 确定性流程，节点间严格串行。复杂工作流中独立节点无法并行，整体耗时受最长路径约束。

### 解决方案

Kahn 拓扑排序将 DAG 分解为 Wave（波次），Wave 内完全并行，Wave 间严格依赖：

```python
waves = build_waves(dag_plan)
# waves = [["node_a"], ["node_b", "node_c"], ["node_d"]]
# Wave 1: node_a 串行
# Wave 2: node_b + node_c 并行
# Wave 3: node_d (依赖 b 和 c)
```

### 实现细节

```
# 老 DagExecutor（Wave 拓扑排序执行）
engine/src/agentportcore/engine/application/dag_executor.py
    ├── build_waves(dag) → list[list[NodeId]]
    ├── execute_wave(session, wave_nodes) → dict[node_id, result]
    └── run_dag(session, dag_plan) → DagResult

# 新 UnifiedOrchestrator（LangGraph StateGraph + Command/Send 并行）
engine/src/agentportcore/engine/orchestrator/unified_orchestrator.py
```

### 失败处理

- Wave 内任一节点失败 → 标记当前 Wave 失败节点
- 后续 Wave 中依赖失败节点的 → 自动跳过
- replanner.py 检测失败 → 生成替代 DAG → 重入队

---

## 3. BoundedCollaboration 加权共识

### 问题

AgentOrch 的多 Agent 协作是简单的"提案 → 审核"两阶段。复杂场景中需要多方不同权重的输入（如 validator + reviewer + proposer + observer），单一 boolean 审核无法表达。

### 解决方案

8 态严格状态机 + role_weights 加权投票：

```
状态机:
  init → proposing → reviewing → validating → consensus ✓
                          ↓ consensus ✗
                       rejected
```

```python
role_weights = {
    "validator": 0.4,  # 最终校验
    "reviewer": 0.3,  # 审查
    "proposer": 0.2,  # 提案
    "observer": 0.1,  # 观察
}
CONSENSUS_THRESHOLD = 0.6

# 加权投票: sum(weight × vote) ≥ threshold → 达成共识
```

### 使用场景

1. **代码审查**: proposer 提交 → reviewer 审查 → validator 最终决定
2. **知识审批**: 多人交叉验证 RAG 结果
3. **复杂决策**: 多角色输入合成最终结论

---

## 4. Federation 联邦路由

### 问题

AgentOrch 是单节点架构，所有 Agent 和 Tool 在同一进程内注册。跨节点协作需要额外的消息队列 + 服务发现。

### 解决方案

AgentPortCore 通过 contracts 层定义 FederationPort，支持跨节点任务路由：

```python
class FederationPort(Protocol):
    async def route_task(
        self,
        task: DagNodeTask,
        available_nodes: list[NodeInfo],
    ) -> NodeInfo: ...
    
    async def execute_remote(
        self,
        node: NodeInfo,
        task: DagNodeTask,
    ) -> TaskResult: ...
```

### 路由策略

| 策略 | 说明 |
|------|------|
| round_robin | 轮询分配 |
| least_load | 选择当前负载最低的节点 |
| capability_match | 匹配 Tool/Agent 能力 |
| geo_affinity | 地域亲和（同区域优先） |

### 与 MCP 的关系

Federation 是 AgentPortCore 内部跨节点协作机制；MCP 是跨平台 Tool/Resource 暴露协议。两者互补：
- MCP Server 可以运行在远程节点
- Federation 决定哪个节点执行哪个 MCP Tool 调用

---

## 5. UnifiedReconciler 统一恢复

### 问题

AgentOrch 的恢复逻辑分散在各个模块：
- Checkpoint 恢复在 langgraph 层
- Run 超时在 scheduler 层
- Ingest 卡壳在 knowledge 层

分散的恢复逻辑难以维护，且容易遗漏边缘场景。

### 解决方案

AgentPortCore 引入 UnifiedReconciler，统一扫描三类异常：

```python
class UnifiedReconciler:
    async def reconcile(self):
        await self._reconcile_leases()  # CAS Lease 过期 → 重入队
        await self._reconcile_checkpoints()  # Checkpoint 中断 → 从断点恢复
        await self._reconcile_ingest()  # Ingest 队列卡壳 → 重新触发
```

### 触发频率

默认 30 秒一次，可通过 `settings.reconcile_interval_seconds` 配置。

### 与 PG LISTEN/NOTIFY 的配合

异常事件（Run 失败、Ingest 卡壳）同时通过 PG NOTIFY 广播，Reconciler 收到事件后立即处理，不必等待下一个扫描周期。

---

## 功能对比矩阵

| 功能 | AgentOrch | AgentPortCore | 优势 |
|------|-----------|-----------|------|
| 调度机制 | asyncio 单节点 | CAS Lease 分布式 | 可横向扩展 |
| DAG 执行 | 串行 Agent-Flow | Wave 并行 | 利用独立节点并行 |
| 多 Agent 协作 | 二元审核 | 加权共识 | 支持多角色不同权重 |
| 跨节点 | ❌ | Federation | 零额外依赖 |
| 恢复机制 | 分散 | UnifiedReconciler | 统一扫描 + 事件驱动 |
| 零额外基础设施 | 需 LangGraph + Redis | 仅 PostgreSQL | 简化运维 |
| 六边形架构 | 部分 | 完整 (domain/ports/services) | 依赖倒置严格 |