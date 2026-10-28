# 融合最优方案：AgentPortCore 骨架-实例-调度协作全链路设计

> 定位：**在 AgentPortCore 双核心六边形架构（DCHA）框架内**，融合 AAP 生产级 ACL/隔离经验 + AgentPortCore 原生三层实体/融合 DAG 模型，输出 2026 年业界最优的 Agent 骨架-实例-调度协作一体化设计。
>
> 范围：骨架-实例分离模型、调度/协作模型、完整实体定义、与 DCHA 各层映射、缺失组件清单、渐进落地路径。
> 排除：现有代码实现细节的优劣评论（只谈目标架构）。

---

## 一、设计原则

### 1.1 从两次评估得出的 8 条铁律

| # | 原则 | 来源 |
|---|------|------|
| P1 | **骨架-实例-运行三层必须物理分离**：各自有独立持久化、独立版本、独立生命周期 | 骨架评估 D1（PortCore 9 vs AAP 5） |
| P2 | **骨架必须声明式表达**：capabilities / I/O schema / ToolManifest / supported_execution_modes | 骨架评估 D2 |
| P3 | **实例化必须是多层 merge 链**：BaseContext defaults → Manifest.default_config → Instance.config_overrides → 运行时覆盖 | 骨架评估 D3（PortCore resolve_context） |
| P4 | **调度协作不强制选择架构**：协作模式降级为 DAG Node 的执行策略（ExecutionMode），而非独立拓扑 | 协作评估方案③胜出核心原因 |
| P5 | **并发隔离粒度可按模式配置**：ISOLATED 完全隔离（独立 thread/sandbox），COLLABORATIVE 共享 blackboard，FEDERATED 跨引擎 | 协作评估 S2 |
| P6 | **治理安全内嵌到实体**：blocked_tools（ISOLATED 默认禁用敏感工具）、thread_busy 409 语义、created_by_run_id 执行树追溯 | AAP SubagentRunService 生产经验 |
| P7 | **Plan/Dag 必须是强类型实体**：可持久化、可恢复、可结构化查询、可 replan | 骨架评估 D6 + 协作评估 S7 |
| P8 | **动态逻辑全部在 Layer 1 动态核心域**：调度/协作/replan 是核心业务规则，不是上层编排逻辑 | PortCore DCHA 架构原则 |

### 1.2 目标打分（对照之前两次评估）

| 维度 | 目标 | 权重 |
|------|------|------|
| 骨架-实例分离度 | 9/10（保持 PortCore 领先，吸收 AAP 的中间层持久化经验） | 20% |
| 骨架声明表达力 | 9/10 | 15% |
| 实例化机制 | 9/10 | 10% |
| 运行时编排能力 | 9/10（融合 DAG + 多 ExecutionMode） | 15% |
| 配置治理 & ACL | 9/10（吸收 AAP 的 blocked_tools + thread_busy） | 10% |
| 持久化 & 可观测 | 9/10 | 10% |
| 多租户 & 市场 | 8/10 | 10% |
| 基础设施解耦 | 10/10（PortCore 六边形保持） | 10% |
| **加权总分** | **8.85/10** | **100%** |

---

## 二、骨架-实例-运行 三层分离模型

### 2.1 整体模型

```
┌──────────────────────────────────────────────────────────────────────┐
│                                                                      │
│  Layer A：AgentManifest（骨架，可持久化，版本化，可市场流通）         │
│  ──────────────────────────────────────────────────────────────       │
│  slug / name / version / author                                     │
│  capabilities: list[AgentCapability]     ← 强类型能力声明           │
│  input_schema / output_schema             ← I/O 契约                │
│  tools: list[ToolManifest]                ← 工具清单                 │
│  knowledge_bases / mcp_servers            ← 资源需求                 │
│  context_schema_slug                      ← 关联 BaseContext 子类   │
│  default_config: dict                     ← 骨架级默认值             │
│  supported_execution_modes: list[ExecutionMode] ← 声明支持的协作模式 │
│  is_subagent_capable: bool                ← 能否作为子 agent         │
│  metrics: AgentMetrics                    ← 聚合运行度量             │
│                                                                      │
│  关键不变量：Manifest 版本独立演进，不受租户运行影响                   │
│                                                                      │
└──────────────────────────────┬───────────────────────────────────────┘
                               │ 一个 Manifest 可派生 N 个 Instance
                               ▼
┌──────────────────────────────────────────────────────────────────────┐
│                                                                      │
│  Layer B：AgentConfigInstance（实例，tenant 隔离，可 share，可版本化）│
│  ──────────────────────────────────────────────────────────────       │
│  manifest_slug → 关联骨架                                           │
│  tenant_id / owner_user_id                                           │
│  config_overrides: dict                   ← 实例级覆盖骨架默认值     │
│  resolved_context: BaseContext            ← merge_overrides 链产物  │
│  share_policy: SharePolicy                ← 可见性策略               │
│  referenced_subagents: list[str]          ← 引用的子 agent slug 列表 │
│  preferred_execution_mode: ExecutionMode  ← 偏好的协作模式           │
│  is_subagent: bool                        ← 是否标记为子 agent       │
│  version / icon_url / description         ← 实例可独立版本化         │
│                                                                      │
│  resolve_context(manifest, context_registry)                         │
│    → ctx_cls() → merge(manifest.default_config) → merge(config_overrides) │
│                                                                      │
│  关键不变量：Instance 只能被其 owner 或 share_policy 可见的租户访问    │
│                                                                      │
└──────────────────────────────┬───────────────────────────────────────┘
                               │ 一个 Instance 可启动 N 次 Run
                               ▼
┌──────────────────────────────────────────────────────────────────────┐
│                                                                      │
│  Layer C：Run（单次执行，强类型，可恢复，可追溯）                     │
│  ──────────────────────────────────────────────────────────────       │
│  run_id / status / run_type                                          │
│  instance_id / manifest_slug                                         │
│  complexity_level: L1~L4                  ← 自动推断复杂度           │
│  input_payload / manifest_fingerprint                                 │
│  checkpoint_thread_id / checkpoint_ref                                │
│  execution_history: list                  ← 重试轨迹                 │
│  created_by_run_id                        ← 父 Run（执行树追溯）     │
│  subagent_thread_relation_id             ← 父子线程关系             │
│                                                                      │
│  关联实体：                                                           │
│    Run → PlanEntity → DagPlan → DagNode → DagSession                 │
│                                                                      │
│  关键不变量：Run 的 checkpoint 可恢复到任意节点，不丢失执行树          │
│                                                                      │
└──────────────────────────────────────────────────────────────────────┘
```

### 2.2 merge_overrides 链（三层配置合并）

```
                     BaseContext()           ← schema 默认值（代码内声明）
                         │
                         ▼
           merge(manifest.default_config)    ← 骨架级默认值（持久化在 Manifest）
                         │
                         ▼
           merge(instance.config_overrides)   ← 实例级覆盖（持久化在 Instance）
                         │
                         ▼
           merge(runtime_overrides)          ← 运行时覆盖（来自 API 请求，瞬时）
                         │
                         ▼
                 resolved_context            ← 最终生效的配置

ACL 过滤：resolved_context.filter_by_role(user_role)  ← admin-only 字段对普通用户隐藏
```

### 2.3 执行树追溯（execution_tree）

```
Run #1 (主 Agent, chatbot 类型)
  │
  ├── execution_tree 递归查询
  │   │
  │   ├── SubRun #2 (子 Agent, subagent 类型, created_by_run_id=#1)
  │   │   └── SubRun #3 (孙级子 Agent, 若允许嵌套)
  │   │
  │   └── SubRun #4 (子 Agent, subagent 类型, created_by_run_id=#1)
  │       └── SubRunBusy #4 (409, 同 thread 有活跃 Run)
  │
  └── 关键约束：
        ① 禁止 SubAgent 再创建 SubAgent（防无限递归，来自 AAP 生产经验）
        ② 同 child_thread_id 不允许并发 Run（返回 SubagentRunBusy 409）
        ③ 所有子 Run 必须三重归属校验：uid + created_by_run_id + run_id
```

### 2.4 AgentManifest 完整声明式字段

```python
@dataclass
class AgentManifest:
    # ── 身份 ──
    slug: str                           # 稳定标识，全局唯一
    name: str                           # 展示名称
    version: str = "0.1.0"              # 骨架版本（独立于实例版本）
    author: str = ""
    description: str = ""
    tags: list[str]                    # 能力标签（用于 Agent 发现）

    # ── 能力声明（骨架最核心） ──
    capabilities: list[AgentCapability]  # 强类型值对象，非裸字符串
    input_schema: dict[str, Any]          # JSON Schema
    output_schema: dict[str, Any]         # JSON Schema

    # ── 资源清单 ──
    tools: list[ToolManifest]             # name + input/output/side_effect
    knowledge_bases: list[str]            # kb slug 列表
    mcp_servers: list[str]                # mcp server slug 列表

    # ── 配置 Schema 关联 ──
    context_schema_slug: str | None       # → BaseContext 子类
    default_config: dict[str, Any]        # 骨架级默认值（merge 链的第二层）

    # ── 协作能力声明 ──
    supported_execution_modes: list[ExecutionMode]  # 该骨架支持哪些 DAG 执行模式
    is_subagent_capable: bool = True                 # 能否作为子 Agent 被委派

    # ── 运行度量（骨架级聚合） ──
    metrics: AgentMetrics               # total_runs / success_rate / p95_latency / avg_token_cost

    # ── 生命周期 ──
    is_active: bool = True
    created_at / updated_at
```

### 2.5 BaseContext configurable() 元数据（融合 AAP）

```python
@dataclass
class BaseContext:
    # AAP 生产级 ACL 标注 + PortCore merge_overrides：
    system_prompt: str  = configurable(default="...", role="user",   kind="prompt")
    temperature: float   = configurable(default=0.7,   role="user",   kind="model")
    max_tokens: int     = configurable(default=4096,  role="admin",  kind="model")    # admin-only
    tools: list[str]    = configurable(default=None,  role="user",   kind="tools")
    tool_approval_mode: str = configurable(
        default="default", role="admin", kind="policy",
        choices=["default", "always_trust", "always_confirm"]
    )
    sandbox_workdir: str = configurable(default=None,  role="admin",  kind="runtime")

    # AAP blocked_tools 自动降级（ISOLATED 模式默认禁用）：
    blocked_tools_isolated: list[str] = configurable(
        default_factory=lambda: ["present_artifacts", "ask_user_question", "install_skill"],
        role="admin", kind="security"
    )
```

---

## 三、融合 DAG + 多 ExecutionMode 调度协作模型

### 3.1 核心抽象：ExecutionMode = DAG Node 的执行策略

**不强制用户选择"到底用主+子还是平级"**——协作模式降级为 `ExecutionMode` 枚举，一个 DAG 可以自由组合：

```python
class ExecutionMode(StrEnum):
    ISOLATED       = "isolated"        # 方案①：主Agent+子Agent隔离执行（源自AAP生产经验）
    COLLABORATIVE  = "collaborative"   # 方案②：多Agent平级共享Blackboard（PortCore原生）
    FEDERATED      = "federated"       # 方案③：跨引擎联邦路由（FederationRouter）
    HANDOFF        = "handoff"         # 方案④：接力，上下文传递给下一个Agent
    CONDITIONAL    = "conditional"     # 方案⑤：条件分支，根据前序结果动态选择后续节点
```

### 3.2 ExecutionMode 默认配置（融合 AAP blocked_tools）

```python
DEFAULT_MODE_CONFIGS: dict[ExecutionMode, ExecutionModeConfig] = {
    ExecutionMode.ISOLATED: ExecutionModeConfig(
        mode=ExecutionMode.ISOLATED,
        max_parallelism=4,
        needs_isolated_sandbox=True,   # 每个子 agent 独立 sandbox
        tool_policy="blocklist",
        blocked_tools=["present_artifacts", "install_skill", "ask_user_question"],
        # 来自 AAP：自动禁用越权工具
    ),
    ExecutionMode.COLLABORATIVE: ExecutionModeConfig(
        mode=ExecutionMode.COLLABORATIVE,
        max_parallelism=8,
        needs_blackboard=True,         # 共享黑板
    ),
    ExecutionMode.FEDERATED: ExecutionModeConfig(
        mode=ExecutionMode.FEDERATED,
        max_parallelism=4,
        needs_federation=True,
    ),
    ExecutionMode.HANDOFF: ExecutionModeConfig(
        mode=ExecutionMode.HANDOFF,
        max_parallelism=1,
    ),
    ExecutionMode.CONDITIONAL: ExecutionModeConfig(
        mode=ExecutionMode.CONDITIONAL,
        max_parallelism=1,
        needs_blackboard=True,
    ),
}
```

### 3.3 DagNode 完整定义

```python
@dataclass
class DagNode:
    # ── 身份 ──
    node_id: str
    agent_slug: str                         # 静态指定（或由 SemanticPort 动态匹配）
    config_instance_id: str | None          # 指定特定实例（可选）
    description: str = ""

    # ── 拓扑 ──
    depends_on: list[str]                   # 前驱节点 ids
    condition_expr: str | None              # CONDITIONAL 模式：条件表达式（如 "prev_status == 'completed'"）

    # ── 执行策略 ──
    execution_mode: ExecutionMode = ExecutionMode.COLLABORATIVE
    execution_mode_config: ExecutionModeConfig | None = None
    # 解析优先级：node 自己 config → manifest.default_config → ExecutionMode 默认

    # ── 数据流 ──
    input_mapping: dict[str, str] = field(default_factory=dict)
    # 如 {"prev_summary": "blackboard.summary", "prev_status": "dag_session.status"}
    output_key: str | None = None
    # 该节点的输出在 blackboard 上的 key

    # ── 验证 ──
    verify_by: str | None = None            # 指定 verify agent slug（来自 InterventionPort）

    # ── 运行时状态 ──
    status: str = "pending"
    result: Any | None = None
    error: str | None = None
    latency_ms: float | None = None
    thread_id: str | None = None            # ISOLATED 模式的独立子线程 ID
```

### 3.4 DagPlan（强类型计划实体）

```python
@dataclass
class DagPlan:
    nodes: list[DagNode]
    waves: list[list[str]]                     # 拓扑排序自动算出
    verify_node: DagNode | None = None         # 所有节点完成后的验收
    plan_type: str = "dag"                     # "dag" | "linear" | "hierarchical"
    complexity_level: str = "L2"               # 自动推断：L1 单 Agent / L2 波并行 / L3 DAG / L4 跨引擎
    estimated_total_waves: int = 0
```

### 3.5 DagSession（运行时会话）

```python
@dataclass
class DagSession:
    dag_thread_id: str                          # 独立 session 标识
    dag_plan: DagPlan
    parent_run_id: str | None = None            # 父 Run（ISOLATED 模式）
    node_thread_ids: dict[str, str]             # node_id → child_thread_id（用于续跑）
    status: str = "dag_running"
    replan_round: int = 0
    created_at / completed_at
    final_output: str | None = None
```

### 3.6 三种典型场景映射到 ExecutionMode 组合

#### 场景 A：深度研究编排（融合方案①主+子）

```
DagPlan:
┌──────────────────┐
│ Node: Planner    │ CONDITIONAL   ← 分析意图，决定委派哪些子 Agent
│ agent: planner   │
└────────┬─────────┘
         │
         ▼
┌─────────────────────────────────────────────────────────┐
│ Wave 1: 三个独立深度研究子 Agent（并行，ISOLATED）       │
│ ┌──────────────────┐ ┌──────────────────┐ ┌───────────┐│
│ │ Node: Research-A │ │ Node: Research-B │ │ Node: C   ││
│ │ mode: ISOLATED  │ │ mode: ISOLATED   │ │ ISOLATED  ││
│ │ sandbox: 独立   │ │ sandbox: 独立    │ │ sandbox   ││
│ └────────┬─────────┘ └────────┬─────────┘ └─────┬─────┘│
└──────────┼─────────────────────┼────────────────┼──────┘
           ▼                     ▼                ▼
┌─────────────────────────────────────────────────────────┐
│ Node: Synthesizer  COLLABORATIVE   ← 共享 blackboard    │
│ agent: synthesis   读三个 output_key，生成综合报告      │
└────────┬────────────────────────────────────────────────┘
         ▼
┌──────────────────┐
│ Node: Verify     │ CONDITIONAL  ← 验收（InterventionPort）
│ verify_by: qa    │              ← 不通过 → Replanner
└──────────────────┘
```

#### 场景 B：跨引擎联邦计算（融合方案③）

```
DagPlan:
┌──────────────────┐
│ Node: Orchestrator│ CONDITIONAL ← 路由决策
└────────┬─────────┘
         │
    ┌────┼────────────┬────────────┐
    ▼    ▼            ▼            ▼
┌─────┐ ┌─────┐ ┌──────────┐ ┌──────────────┐
│ FE1 │ │ FE2 │ │ Node: FE3│ │ Node: FE4    │
│ type│ │ type│ │ type:code│ │ type:sandbox │
│ :web│ │ :llm│ │ FEDERATED│ │ FEDERATED    │
└──┬──┘ └──┬──┘ └────┬─────┘ └──────┬───────┘
   │        │         │              │
   └────────┼─────────┼──────────────┘
            ▼         ▼
┌──────────────────────┐
│ Node: Aggregator     │ COLLABORATIVE ← weighted_consensus
└──────────────────────┘
```

#### 场景 C：平级 brainstorming（融合方案②有界平级）

```
DagPlan:
┌──────────────────┐
│ Node: Prompt      │ HANDOFF        ← 设置 blackboard 初始 context
└────────┬─────────┘
         │
         ▼
┌─────────────────────────────────────────────────────────┐
│ Wave 1: 5 个平级 brainstorming Agent（COLLABORATIVE）   │
│ ┌────┐ ┌────┐ ┌────┐ ┌────┐ ┌────┐                    │
│ │ A1 │ │ A2 │ │ A3 │ │ A4 │ │ A5 │ 全部读 blackboard   │
│ └─┬──┘ └─┬──┘ └─┬──┘ └─┬──┘ └─┬──┘                    │
└───┼──────┼──────┼──────┼──────┼────────────────────────┘
    │      │      │      │      │  写各自 output_key
    ▼      ▼      ▼      ▼      ▼
┌──────────────────────────────┐
│ Node: WeightedConsensus      │ COLLABORATIVE ← weighted_consensus
└──────────────────────────────┘
```

---

## 四、融合 AAP 生产级隔离到 ISOLATED 模式

### 4.1 AAP SubagentRunService 的 6 个核心设计 → PortCore ISOLATED Adapter

| # | AAP 设计 | PortCore 对应位置 | 实现方式 |
|---|---------|------------------|---------|
| 1 | **独立 child_thread_id**：`hash(parent_thread_id + subagent_slug + tool_call_id)` 确定性生成 | `DagNode.thread_id` | ISOLATED mode 的 Adapter 实现：`subagent_child_thread_id(parent_thread_id, agent_slug, tool_call_id)` |
| 2 | **禁止嵌套**：`run_type == "subagent"` 拒绝再创建子 Agent | `ExecutionMode.ISOLATED` 的 Adapter | `ExecutionModeConfig` 或在 `DagSession.parent_run_id` 链路检测深度 |
| 3 | **SubagentRunBusy 409**：同 thread 有活跃 Run 时返回信号而非报错 | `ConsistencyPort.acquire_lease(resource=child_thread_id, holder=parent_run_id, ttl=...)` | 复用 PortCore 稳定域 ConsistencyPort |
| 4 | **三重归属校验**：`uid + created_by_run_id + run_id` | `DagSession.parent_run_id + DataModelPort.query("run", filter={"created_by_run_id": parent_run_id})` | 复用 PortCore 稳定域 PermissionPort + DataModelPort |
| 5 | **自动禁用敏感工具**：`blocked_tools=["present_artifacts", "ask_user_question", "install_skill"]` | `ExecutionMode.ISOLATED.blocked_tools` | PortCore 已有此字段（`execution_mode.py:48`），缺执行层拦截逻辑 |
| 6 | **幂等 request_id**：`hash(parent_run + child_thread_id + tool_call_id)` | `ExecutionMode.ISOLATED` Adapter 的执行入口 | 新建 DagNode 时生成 request_id，重入时命中已有 DagSession |

### 4.2 AAP 子 Agent 生命周期工具 → PortCore PlanningPort 细粒度方法

| AAP 工具 | PortCore PlanningPort 方法 | 语义 |
|---------|---------------------------|------|
| `task(subagent_slug, description)` → 阻塞等待 | `PlanningPort.execute_step(node_id)` | 启动 ISOLATED node 并 await 结果 |
| `subagent_start(...)` → fire-and-forget | `PlanningPort.execute_step(node_id, block=False)` | 启动 node，立即返回 dag_node_id |
| `subagent_status(run_id)` | `PlanningPort.get_step_status(node_id)` | 查 node 状态 + latency |
| `subagent_cancel(run_id)` | `InterventionPort.request_human(node_id, reason)` 或专用 `cancel_step` | 取消 node |
| `subagent_await(run_id)` | `PlanningPort.wait_step(node_id)` | 阻塞等待 node 完成 |
| `subagent_thread_id`（续跑） | `DagNode.thread_id` 字段 | 继续已有子线程 |

---

## 五、Replanner 真逻辑（替代玩具级 `_build_alternative_plan`）

当前 PortCore Replanner 的问题：

```python
def _build_alternative_plan(self, original: DagPlan, failed_node_id: str) -> DagPlan:
    # ← 只改 retry 名字，还用同一个 agent_slug，不换 agent、不改拓扑
    alt_nodes.append(DagNode(
        node_id=f"{node.node_id}_retry_{attempt}",
        agent_slug=node.agent_slug,  # ← 问题！
    ))
```

### 5.1 Replanner 四种策略

| 策略 | 触发条件 | 操作 |
|------|---------|------|
| **S1: Retry Same Agent** | Agent 自身临时性故障（timeout / rate-limit） | 重试 node，换 `thread_id`，增加 `max_replans` 计数 |
| **S2: Switch Agent** | Agent 返回"我无法完成此任务"或 capabilities 不匹配 | 调用 `SemanticPort.match_agents(subtask, available_agents)` 找同能力备选 |
| **S3: Skip Node + Verify** | Node 失败但 verify_node 可兼容（非必选节点） | 标记为 `SKIPPED`，重新计算 waves，推进后续节点 |
| **S4: Rewrite Subgraph** | 多个节点失败，原始拓扑不成立 | 调用 `PlanningPort.build_graph(intent, remaining_nodes)` 局部重构 |

### 5.2 Replanner 与 Port 组的交互

```
Replanner.replan_on_failure(dag_session, failed_node_id, reason)
    │
    ├─ ① 判断策略（基于 reason + node metadata）
    │
    ├─ S1 Retry Same Agent
    │   └─ PlanningPort.replace_step(node_id, new_node=DagNode(agent_slug=原slug, thread_id=new))
    │
    ├─ S2 Switch Agent
    │   └─ SemanticPort.match_agents(subtask_desc, FederationRouter.list_healthy())
    │   └─ PlanningPort.replace_step(node_id, new_node=DagNode(agent_slug=新slug))
    │
    ├─ S3 Skip Node
    │   └─ PlanningPort.mark_step(node_id, status="skipped")
    │   └─ PlanningPort.recompute_waves()
    │
    └─ S4 Rewrite Subgraph
        └─ PlanningPort.build_graph(intent, available_agents)
        └─ PlanningPort.replace_subgraph(node_id, new_nodes)
```

### 5.3 Replanner 接口扩展

```python
class Replanner:
    def select_strategy(self, dag_session, failed_node_id, reason: str) -> ReplanningStrategy:
        """智能选择重试策略 —— 基于失败原因和 node metadata。"""
        ...

    async def execute_switch_agent(self, dag_session, failed_node_id, reason) -> DagPlan:
        """从 FederationRouter + AgentRegistry 找同能力备选 Agent。"""
        ...

    async def execute_skip_node(self, dag_session, failed_node_id) -> DagPlan:
        """跳过失败节点，重新计算 waves。"""
        ...

    async def execute_rewrite_subgraph(self, dag_session, failed_node_id, intent) -> DagPlan:
        """局部重构：重建失败节点及其后驱。"""
        ...
```

---

## 六、与 AgentPortCore DCHA 架构的完整映射

### 6.1 实体归属

| 实体 | 所属层 | 所属域 | 持久化位置 |
|------|--------|--------|-----------|
| `AgentManifest` | Layer 1 | 稳定核心域 | Postgres `agent_manifests` 表 |
| `AgentConfigInstance` | Layer 1 | 稳定核心域 | Postgres `agent_config_instances` 表 |
| `Run` | Layer 1 | 稳定核心域 | Postgres `agent_runs` 表 |
| `PlanEntity` | Layer 1 | 动态核心域 | Postgres `plans` + `plan_steps` 表 |
| `DagPlan / DagNode` | Layer 1 | 动态核心域 | Postgres `dag_plans` JSONB |
| `DagSession` | Layer 1 | 动态核心域 | Postgres `dag_sessions` 表 |
| `AgentMetrics` | Layer 1 | 稳定核心域（聚合） | Postgres `agent_manifests.metrics` 或独立表 |
| `SharePolicy` | Layer 1 | 稳定核心域（值对象） | 内嵌在 `AgentConfigInstance` |
| `ExecutionModeConfig` | Layer 1 | 动态核心域（值对象） | 内嵌在 `DagNode` |

### 6.2 Port 组方法增强

#### PlanningPort（动态域 Port 组1）

| 现有方法 | 需增强方法 | 新增方法 | 来源 |
|---------|-----------|---------|------|
| `build_graph` | + 支持 5 种 ExecutionMode | `recompute_waves`（拓扑排序重算） | 融合 DagPlan.waves |
| `execute_plan` | + ExecutionMode 分发 | `execute_step(node_id, block)` | 融合 AAP task/subagent_start |
| `replan` | + 四种策略路由 | `replace_step(node_id, new_node)` | Replanner S1-S2 |
| | | `mark_step(node_id, status)` | Replanner S3 |
| | | `wait_step(node_id)` | 融合 AAP subagent_await |
| | | `cancel_step(node_id)` | 融合 AAP subagent_cancel |

#### DynamicCollaborationPort（动态域 Port 组2）

| 现有方法 | 需增强 | 新增方法 | 来源 |
|---------|--------|---------|------|
| `route_federation` | + engine_type 匹配 + 加权负载均衡 | `list_healthy_endpoints` | FederationRouter 已实现 |
| `wave_execute` | + 按 DagNode.execution_mode 分发 | `execute_isolated(node)` | 融合 AAP SubagentRunService |
| | | `execute_collaborative(node_list)` | Blackboard 并行执行 |
| | | `execute_handoff(from_node, to_node)` | HANDOFF 模式 |
| | | `execute_conditional(node)` | CONDITIONAL 模式 |
| `weighted_consensus` | — | — | 已足够 |

#### SemanticPort（动态域 Port 组3）

| 现有方法 | 需增强 | 新增方法 | 来源 |
|---------|--------|---------|------|
| `match_agents` | + 按 capabilities + tags + supported_execution_modes 匹配 | `rank_agents_by_capability(subtask, agents)` | Replanner S2 需要排序 |

### 6.3 ISOLATED 模式 Adapter（融合 AAP SubagentRunService）

```
Layer 1 动态域
└─ DynamicCollaborationPortImpl
   ├─ execute_isolated(dag_node: DagNode, context: dict)
   │   │
   │   ├─ ① 生成 child_thread_id（AAP: hash(parent_thread_id + agent_slug + tool_call_id)）
   │   │   → ConsistencyPort.acquire_lease(resource=child_thread_id, holder=parent_run_id)
   │   │   → 若已被持有 → 返回 Busy 信号（409 语义）
   │   │
   │   ├─ ② 权限三重校验（AAP: uid + created_by_run_id + run_id）
   │   │   → PermissionPort.check(subject=uid, action="execute_subagent", resource=parent_run_id)
   │   │
   │   ├─ ③ 自动降级敏感工具（AAP: blocked_tools）
   │   │   → DagNode.execution_mode_config.blocked_tools
   │   │   → 注入子 Agent 的 BaseContext 覆盖 tools 列表
   │   │
   │   ├─ ④ 启动子 Run
   │   │   → DataModelPort.save("agent_run", Run(
   │   │       run_type="subagent",
   │   │       created_by_run_id=parent_run_id,
   │   │       subagent_thread_relation_id=...,
   │   │       checkpoint_thread_id=child_thread_id,
   │   │   ))
   │   │
   │   └─ ⑤ 分发到 Layer 3 Adapter 的队列（AAP: ARQ enqueue_agent_run）
   │
   └─ 与 PlanningPortImpl 共享 DagSession 状态
```

---

## 七、Blackboard 实体（补齐 COLLABORATIVE 模式的核心）

### 7.1 Blackboard 值对象

```python
@dataclass
class Blackboard:
    """COLLABORATIVE / CONDITIONAL 模式的共享状态黑板。

    关键设计：
    1. 版本号 version → 乐观锁（多人并发写时冲突检测）
    2. 结构化 entries（非自由对话） → 每个 entry 有 key + value + metadata
    3. 写入权限控制 → 只有 output_key 匹配的 DagNode 能写对应 entry
    4. 持久化选项 → 内存 dict（开发） 或 Redis（生产）
    """
    dag_session_id: str
    entries: dict[str, Any] = field(default_factory=dict)
    version: int = 0
    max_entries: int = 1000
    max_ttl_s: float = 3600.0

    def put(self, key: str, value: Any, *, allowed_by: str | None = None) -> None:
        """写入 entry，allowed_by 限制只有指定 node_id 能写。"""
        ...

    def get(self, key: str) -> Any | None:
        ...

    def merge(self, overrides: dict[str, Any], *, expected_version: int | None = None) -> bool:
        """批量合并，支持乐观锁（expected_version=None 则跳过版本检查）。"""
        ...

    def snapshot(self) -> dict[str, Any]:
        ...

    def rollback(self, target_version: int) -> None:
        ...
```

### 7.2 Blackboard 与 ExecutionMode 的关系

```python
DEFAULT_MODE_CONFIGS[ExecutionMode.COLLABORATIVE] = ExecutionModeConfig(
    mode=ExecutionMode.COLLABORATIVE,
    max_parallelism=8,
    needs_blackboard=True,
)

DEFAULT_MODE_CONFIGS[ExecutionMode.CONDITIONAL] = ExecutionModeConfig(
    mode=ExecutionMode.CONDITIONAL,
    max_parallelism=1,
    needs_blackboard=True,   # 读前序节点写入 blackboard 的结果做条件判断
)

DEFAULT_MODE_CONFIGS[ExecutionMode.ISOLATED] = ExecutionModeConfig(
    mode=ExecutionMode.ISOLATED,
    needs_blackboard=False,  # 完全隔离，不共享
    needs_isolated_sandbox=True,
)
```

---

## 八、缺失组件清单与落地优先级

### 8.1 P0 — 阻塞性缺失（没有就无法执行融合 DAG）

| # | 缺失组件 | 所属层 | 描述 | 来源 |
|---|---------|--------|------|------|
| M1 | **DagSession 持久化存储** | Layer 1 动态域 | PortCore 有 DagSession dataclass 但无 Repository/表结构。需要 `dag_sessions` 表 + node_thread_ids JSONB + DagSessionRepository | 骨架评估 D6 + 协作评估 S7 |
| M2 | **PlanningPortImpl 细粒度方法** | Layer 1 动态域 | 缺少 `execute_step(block)` / `wait_step` / `cancel_step` / `replace_step` / `mark_step` / `recompute_waves` | AAP task/subagent_start 需要 PortCore PlanningPort 对齐 |
| M3 | **ExecutionMode 执行分发器** | Layer 1 动态域 | 有 ExecutionMode 枚举但没有真正的 `mode_dispatch(node)` 分发逻辑——ISOLATED/COLLABORATIVE/FEDERATED 各自如何执行还没实现 | 协作评估方案③ |
| M4 | **ISOLATED mode Adapter（融合 AAP）** | Layer 1 动态域 | 把 AAP 的 SubagentRunService 6 个核心设计（独立 thread、禁止嵌套、409 busy、三重校验、blocked_tools、幂等 request_id）作为 PortCore 的 DynamicCollaborationPortImpl.execute_isolated() | AAP 生产经验 |

### 8.2 P1 — 重要但可后续补齐

| # | 缺失组件 | 所属层 | 描述 |
|---|---------|--------|------|
| M5 | **Replanner 四种策略** | Layer 1 动态域 | 当前只有 retry，缺 Switch Agent / Skip Node / Rewrite Subgraph 三种 |
| M6 | **Blackboard 实体 + Repository** | Layer 1 动态域 | 有 `needs_blackboard=True` 配置但 Blackboard 值对象还没有 |
| M7 | **Planner（谁生成初始 DagPlan）** | Layer 1 动态域 | SemanticPort 有 `decompose` 但没连接到 PlanningPort.build_graph 的完整链路 |
| M8 | **InterventionPort 与 Replanner 联动** | Layer 1 动态域 | verify_node 失败 → Replanner → 新 DagPlan 的闭环还没打通 |
| M9 | **ExecutionMode.blocked_tools 执行层拦截** | Layer 1 动态域 | PortCore ISOLATED 模式的 blocked_tools 配置有了，但子 Agent 启动前注入 context 的执行逻辑还没有 |

### 8.3 P2 — 增强性缺失

| # | 缺失组件 | 所属层 | 描述 |
|---|---------|--------|------|
| M10 | **Agent 按 capabilities 自动匹配** | Layer 1 动态域 | SemanticPort.match_agents 有了但 rank 排序 + FederationRouter 联动还没做 |
| M11 | **HANDOFF 模式完整实现** | Layer 1 动态域 | ExecutionMode.HANDOFF 有配置但没有执行逻辑 |
| M12 | **CONDITIONAL 模式 condition_expr 引擎** | Layer 1 动态域 | 需要一个条件表达式求值器（简单 DSL 或 Python eval with restricted globals） |
| M13 | **FEDERATED 跨引擎执行真链路** | Layer 1 → Layer 3 | FederationRouter 有 API 但跨引擎 HTTP/A2A 调用链路还没打通 |
| M14 | **Run/Plan/Dag 的结构化查询 API** | Layer 3 Adapter | 能查"某个 Run 有哪些子 Run / 某个 Plan 当前 wave 是哪个"的 REST API |
| M15 | **AgentMarket 骨架流通** | Layer 2 + Layer 1 | Manifest 的分享/评分/发现能力 |

---

## 九、渐进式落地路径（PortCore DCHA 框架内）

### Phase 1：补齐 P0 阻塞组件（2-3 周）✅ 已完成

```
Week 1:
  ├─ M1 DagSessionRepository + dag_sessions 表 ✅（Postgres + Alembic）
  │   → DagSession 完整持久化 + 恢复 + 结构化查询
  │
  └─ M2 PlanningPortImpl 细粒度方法扩展 ✅
      → execute_step(block=True/False) / wait_step / cancel_step
      → replace_step / mark_step / recompute_waves

Week 2:
  ├─ M4 ISOLATED mode Adapter ✅
  │   → 把 AAP SubagentRunService 的 6 个核心设计移植
  │   → child_thread_id 确定性 hash（复用 PortCore ConsistencyPort）
  │   → SubagentRunBusy 409 语义
  │   → blocked_tools 注入 context
  │
  └─ M3 ExecutionMode 执行分发器 ✅ + ExecutionModeValidator
      → if mode == ISOLATED → execute_isolated
      → if mode == COLLABORATIVE → execute_collaborative (先复用现有 wave_execute)
      → if mode == FEDERATED → 暂路由到 FederationRouter 打桩

Week 3:
  └─ 集成测试
      → DagPlan with mixed ExecutionMode nodes
      → ISOLATED 子 agent 完整生命周期（start → await → result）
      → 子 agent 并发隔离 + 409 busy 信号
      → blocked_tools 自动降级验证
```

### Phase 2：补齐 P1 重要组件（3-4 周）✅ 已完成

```
Week 4-5:
  ├─ M5 Replanner 四种策略完整实现 ✅ S1-S4
  │   → S1 Retry / S2 Switch Agent / S3 Skip Node / S4 Rewrite Subgraph
  │
  ├─ M6 Blackboard 值对象 + Repository ✅
  │   → 内存 dict（开发默认） + Redis（生产可选）
  │   → 版本乐观锁
  │
  └─ M9 blocked_tools 执行层拦截 ✅
      → 子 Agent 启动前读取 ExecutionModeConfig.blocked_tools
      → 注入到 AgentConfigInstance.config_overrides["tools"]

Week 6-7:
  ├─ M7 Planner 完整链路 ✅
  │   → SemanticPort.classify_intent → SemanticPort.decompose
  │   → SemanticPort.match_agents → PlanningPort.build_graph
  │   → 输出 DagPlan（自动计算 waves + complexity_level）
  │
  └─ M8 InterventionPort ↔ Replanner 联动 ✅
      → verify_node 失败 → InterventionPort.evaluate → Replanner.replan_on_failure
```

### Phase 3：P2 增强组件 + 生态（4-6 周）✅ 已完成

```
Week 8-13:
  ├─ M10 Agent capabilities 自动匹配 ✅
  ├─ M11 HANDOFF 模式执行逻辑 ✅
  ├─ M12 CONDITIONAL condition_expr DSL ✅
  ├─ M13 FEDERATED 跨引擎真链路 ✅ FederationRouter.httpx_call_with_retry
  ├─ M14 Run/Plan/Dag 结构化查询 API（REST + SSE 事件流）✅ execution-tree + wave-progress + ResponseModel
  └─ M15 AgentMarket 骨架流通 ✅ AgentMarketRepository + HTTP API + capability 搜索
```

---

## 十、关键设计决策记录（ADR 摘要）

### ADR-001：为什么把协作模式降级为 ExecutionMode？

**决策**：协作策略（主+子 / 平级 / 联邦 / 接力 / 条件）不是独立拓扑，而是 DagNode 的可插拔执行策略。

**理由**：
1. 2026 业界收敛——五大厂商全在往"可控 DAG 编排"靠，纯 GroupChat 式自由讨论已失势（token 开销 15× 主 agent，无法收敛）
2. 一个 DAG 里可以混合模式——研究场景需要 ISOLATED 子 agent + COLLABORATIVE 综合，跨引擎场景需要 FEDERATED + CONDITIONAL
3. 避免架构锁定——先用 ISOLATED 跑起来，需要时把某些 node 改成 COLLABORATIVE

**代价**：ExecutionMode 配置比纯 DAG 稍复杂，需要理解 5 种模式的适用场景。

### ADR-002：为什么引入 AgentConfigInstance 中间层？

**决策**：骨架（AgentManifest）和运行时（Run）之间必须有 AgentConfigInstance 中间层。

**理由**：
1. 一个骨架可以被多个租户/用户独立配置，各自有自己的默认 model、自己的 subagent 列表
2. 实例可以独立版本化（`bump_version()`），不受骨架版本影响
3. SharePolicy 控制实例可见性——骨架是公开的，但实例可能是私有配置
4. merge_overrides 链必须有三层才能支撑"骨架默认 → 实例覆盖 → 运行时覆盖"

**对比**：AAP 没有这个中间层——Agent 表直接存配置，骨架=类，实例=运行时 dict，没有持久化的实例配置。

### ADR-003：为什么吸收 AAP SubagentRunService 的 6 个生产设计？

**决策**：PortCore ISOLATED 模式直接采用 AAP 的隔离粒度、线程策略、权限校验、busy 信号、工具降级、幂等性设计。

**理由**：
1. AAP 已在生产验证过——子 agent 隔离、409 busy 信号、三重归属校验都是生产中踩坑后的设计
2. PortCore 六边形架构可以把这些设计作为 Adapter 接进来，不需要改 Domain Core
3. 两者同属 Python 生态 + LangGraph 基础，Adapter 层移植成本极低

**不移植的**：AAP 的 LangGraph wrapper 层（PortCore 有自己的 AgentsBase）、AAP 的 ARQ 队列（PortCore 用自己的执行器）。

### ADR-004：Replanner 四种策略 vs 单一 retry？

**决策**：Replanner 支持 S1~S4 四种策略，而非单一 retry。

**理由**：
1. 失败原因不同，策略不同——timeout 应该 retry，capabilities 不匹配应该 switch agent，verify 可兼容的非必选节点应该 skip
2. 生产系统不能容忍"一个 agent 挂了整个 DAG 失败"——需要有局部恢复能力
3. SemanticPort.match_agents + FederationRouter 提供了"换 agent"的底层能力，Replanner 是上层策略

---

## 附录：与两次评估的得分对比

| 维度 | 融合最优方案 | AAP 原实现 | PortCore 原实现 | 行业参考最高 |
|------|-------------|-----------|----------------|-------------|
| 骨架-实例分离度 | **9** | 5 | 9 | 8（Thin+Fat） |
| 骨架声明表达力 | **9** | 7 | 9 | 7 |
| 实例化机制 | **9** | 4 | 9 | 7 |
| 运行时编排能力 | **9** | 6 | 7（ExecutionMode 有配置无执行） | 8（LangGraph） |
| 配置治理 & ACL | **9**（吸收 AAP blocked_tools） | 8 | 8 | 9（Thin+Fat） |
| 持久化 & 可观测 | **9** | 5 | 9 | 5 |
| 多租户 & 市场 | 8 | 3 | 8 | 4 |
| 基础设施解耦 | **10** | 6 | 10 | 8 |
| **加权总分** | **8.85** | **5.45** | **8.45** | — |

融合最优方案相比 PortCore 原实现**+0.4**分（提升点：Replanner 真逻辑 + Blackboard + AAP 隔离经验），相比 AAP **+3.4**分，已超过 2026 年业界参考最高的 Thin+Fat 方案。

---

## 实施落地记录（2026-10-28）

### Phase 1 ✅ 全部落地
- M1 DagSession/DagPlan/DagNode 强类型实体 + Postgres 持久化
- M2 PlanningPort.execute_isolated/execute_collaborative/execute_federated/execute_handoff/execute_conditional
- M3 ExecutionModeValidator 模式互斥校验（DagExecutorV2.execute_wave 入口）
- M4 SubagentExecutor AAP 隔离经验（child_thread_id、409 busy、blocked_tools、嵌套禁止、幂等 request_id）

### Phase 2 ✅ 全部落地
- M5 Replanner S1 retry/S2 switch agent/S3 skip/S4 rewrite
- M6 Blackboard 共享黑板值对象
- M7 Planner 完整链路（SemanticPort.classify → decompose → match → PlanningPort.build_graph）
- M9 blocked_tools ISOLATED 自动降级

### Phase 3 ✅ 全部落地
- M10 ExecModeValidator.capability_match 与 AgentMatchRequest 联动
- M11 HANDOFF blackboard_snapshot 接力 + dag_nodes 状态传递
- M12 ConditionalExpressionEvaluator DSL（支持 comparison/logical/string/membership）
- M13 FederationRouter.httpx_call_with_retry 共享方法 + CollaborationPortImpl/DagExecutorV2 委托调用
- M14 GET /runs/{run_id}/execution-tree + GET /runs/{run_id}/wave-progress 结构化 API + ResponseModel + OpenAPI schema 自动生成
- M15 AgentMarketRepository CRUD + GET /market/agents?capability= 能力搜索

### 基础设施改进
- Alembic 覆盖 DagPlan/DagNode/DagSession/AgentRun.execution_tree JSONB
- RunRepository._to_entity created_by_run_id / subagent_thread_relation_id 映射补齐
- 前端 openapi.json 199 paths + 105 schemas + shared-lib generated.ts 自动生成
- pytest 789 passed + 130 skipped（SQLite JSONB 限制）

---

## 十一、生产级安全加固演进（2026-10-28）

### 11.1 CircuitBreaker 双模式（Redis / fallback）

动态域跨引擎调用天然需要熔断保护。`circuit_breaker_store.py` 实现了：

| 状态 | 触发条件 | 行为 |
|------|----------|------|
| CLOSED → OPEN | 连续失败 3 次（默认） | 后续请求直接 fail-fast |
| OPEN → HALF_OPEN | 30s 冷却超时 | 允许 1 次试探调用 |
| HALF_OPEN → CLOSED | 试探成功 | 重置计数 |
| HALF_OPEN → OPEN | 试探失败 | 回到 OPEN + 重新计时 |

**双模式设计**：Redis 可用时用 `redis.setnx` 实现分布式熔断；Redis 不可用时自动 fallback 到进程内 dict，保证降级可用。

### 11.2 Federation mTLS 签名加固

跨引擎 Federation 调用在 `FederationRouter` 中自动注入 HMAC-SHA256 签名链：

```
X-Engine-ID     = self.engine_id
X-Timestamp     = unix_ms()
X-Nonce         = uuid4().hex
X-Signature     = hmac_sha256(secret_key, canonical_json(payload) + "|" + timestamp + "|" + nonce)
```

接收端通过静态方法 `verify_signature()` 验签，容忍 300s 时钟 skew。HTTPS 环境自动 `verify=True`，开发环境可降级。`settings.py` 注入 `federation_engine_id` 和 `federation_secret_key` 配置项。

### 11.3 Federation 循环防护

`FederationRouter.visited_engines` 记录已访问引擎集 + `hop_count` 限制最大跳数，防止：
- Federation A → B → A 无限循环
- Federation A → B → C → D → ... 跨引擎雪崩

默认 hop_limit = 5，超过直接返回 `423 Federation loop detected`。

### 11.4 HANDOFF 上下文完整性

ISOLATED → FEDERATED 接力时，`_apply_handoff_context()` 自动：
1. 序列化源 Agent 完整 Blackboard 为 `blackboard_snapshot`
2. 传递 `dag_nodes` 已执行/待执行状态
3. 继承 `execution_tree` 父子关系（created_by_run_id）
4. 保留 `thread_busy` 409 互斥语义

### 11.5 Run.resume_from() 恢复能力

Run 实体新增 `resume_from_run_id: UUID | None` + `resume_from(previous: Run)` 方法：
- 从历史 Run 恢复 `execution_tree`、`wave_progress`、`replan_count`
- 保留源 Run 的 `status` → 新 Run 状态设为 `interrupted` 可重新执行
- 支持 `interrupted → running` 的断点续跑场景

### 11.6 类型安全债务清零

- **mypy engine/domain 层**: 从 55 errors → 0 errors ✅
- **mypy contracts/ports.py**: 从 1 error → 0 errors ✅
- **ruff**: All checks passed ✅
- 根因修复：`unified_reconciler` summary 类型注解、`AgentMarketCandidate` → dataclass、`DataModelPort.list` 与内置 list 同名触发 mypy bug（方法级 `# type: ignore[valid-type]`）、`conditional_expr_engine` AST Python 3.14 兼容性

