# AgentPortCore 架构文档

# 📚 AgentPortCore 文档索引

| 文档 | 读者 | 内容 |
|------|------|------|
| [README.md](../README.md) | 所有人 | 项目总览、特性地图、快速启动 |
| **[ARCHITECTURE.md](./ARCHITECTURE.md)** | **所有开发者** | **架构全景：核心机制 / 协议栈 / 部署 / 技术栈 / I-O 契约 / ExecutionMode（本文档）** |
| [PORT_ADAPTER.md](./PORT_ADAPTER.md) | 架构师 / 资深后端 | 契约优先的双核心端口-适配器：分层模型 / 双核心 / 端口-适配器 / 十条铁律 |
| [ORCHESTRATION.md](./ORCHESTRATION.md) | 后端 / 架构师 | 双态编排架构（外层主骨架 + 四级阶梯规划） |
| [PERMISSION.md](./PERMISSION.md) | 后端 / 安全 | RBAC + ReBAC + ABAC 组合权限系统与独立授权服务 |
| [MEMORY.md](./MEMORY.md) | 后端 | 六层认知记忆架构与协调器 |
| [KNOWLEDGE.md](./KNOWLEDGE.md) | 后端 | RAG / 知识库（ParadeDB 多策略检索管道） |
| [OBSERVABILITY.md](./OBSERVABILITY.md) | 后端 / SRE | 可观测性与追踪体系（OTel / Metrics / SLO / 告警） |
| [EVALUATION.md](./EVALUATION.md) | 后端 / QA | 三层评测集体系 + 17 维官方框架能力评分 |
| [ARCHITECTURE_QUICKSTART.md](./ARCHITECTURE_QUICKSTART.md) | 新入职者 | 5 分钟快速理解架构 |
| [deployment.md](./deployment.md) | SRE / 运维 | 生产部署 Runbook、K8s Helm、DB Migration 管理 |
| [ADR-001-port-protocol-source.md](./ADR-001-port-protocol-source.md) | 架构师 | 端口协议源码溯源决策记录 |
| [unique-features.md](./unique-features.md) | 产品/客户 | AgentPortCore 独有特性列表 |
| [sandbox-api.md](./sandbox-api.md) | Sandbox 开发者 | 沙箱 API 规范 |
| [CHANGELOG.md](./CHANGELOG.md) | 所有人 | 版本迭代记录 |
| [openapi.json](./openapi.json) | API 消费者 | OpenAPI 3.0 规范 |

---

> 分布式多 Agent 编排平台 — 契约优先的双核心端口-适配器架构（CFDCPAA）+ ParadeDB 单库底座，代码组织架构（PORT_ADAPTER）/ 权限 / 编排 / 记忆 / 知识库 / 评测体系各自独立成篇。

---

## 架构命名

### 短名 · 日常用语
**双核心端口-适配器架构**（Dual-Core Ports and Adapters Architecture，缩写 DCPAA）

> 端口-适配器架构（Ports and Adapters Architecture）由 Alistair Cockburn 在 2005 年论文中提出：核心域居中定义 Port 协议，外围各方向由 Adapter 实现对接。
>
> 本项目 Domain Core 按变化速率拆分为 **stable + dynamic 双核心**，这是对经典端口-适配器架构的核心增强。

### 全名 · 正式文档
**契约优先的双核心端口-适配器架构**（Contract-First Dual-Core Ports and Adapters Architecture，缩写 CFDCPAA）

全名在短名基础上补充了 "Contract-First"——强调 Layer 0 跨包契约层的地基地位，所有上层对接先定义 Protocol 再实现。

---

## Layer 编号约定

**数字越小越基础 / 越被依赖 / 变化越慢。Layer 0 = 地基。**

| Layer | 名称 | 物理目录 | 变化速率 | 铁律约束 |
|-------|------|---------|---------|---------|
| **4** | 产品消费层 | `apps/product_a/`、`frontend/` | 产品级（季度/年度） | 铁律不约束 |
| **3** | 适配器层 | `server/`、`agents/`、`interfaces/`、`infrastructure/`、`protocol/`、`adapters/`、`orchestrator/`、`planning/` | 技术栈级 | Rule 1-3 |
| **2** | 应用门面层 | `application/` | 业务流级 | Rule 4-6 |
| **1** | 领域核心层 | `domain/stable/`、`domain/dynamic/`、`domain/ports/`、`domain/entities/` | stable=季度, dynamic=周/日 | Rule 7-9 |
| **0** | 跨包契约层 | `contracts/`、`shared/` | 跨包级（最慢） | Rule 10（Core 不能反向依赖） |

依赖方向：`Layer 4 → 3 → 2 → 1 → 0`（单调递减）

---

## 1. 架构概览（契约优先的双核心端口-适配器架构）

```
┌──────────────────────────────────────────────────────────────┐
│ Layer 4: 产品消费层 (apps/product_a/, frontend/)              │
│  最外层消费者，通过 HTTP 或 EnginePort Protocol 调用 Engine    │
└────────────────────────────────┬─────────────────────────────┘
                                 │
┌────────────────────────────────▼─────────────────────────────┐
│ Layer 3: 适配器层 (外围技术翻译)                               │
│                                                              │
│  【入站方向】 FastAPI REST / CLI / SSE Telemetry / Protocol   │
│  engine/src/agentportcore/engine/server/                     │
│  engine/src/agentportcore/engine/adapters/                   │
│                                                              │
│  【出站方向】 Postgres / LLM Gateway / EventBus / Sandbox     │
│  engine/src/agentportcore/engine/infrastructure/             │
│  【独立服务】 authz-service :5052（授权决策，详见 PERMISSION.md）│
│                                                              │
│  硬边界: 只 import application（use_cases）                    │
└────────────────────────────────┬─────────────────────────────┘
                                 │ CoreFacadePort / DynamicPortBundle (构造注入)
┌────────────────────────────────▼─────────────────────────────┐
│ Layer 2: 应用门面层 (统一编排入口)                              │
│  application/use_cases：双态编排主骨架收口（main_skeleton_runner）│
│  contracts/ports.py = Layer 2 ↔ Layer 1 唯一跨层契约         │
│  详见 ORCHESTRATION.md                                        │
└────────────────────────────────┬─────────────────────────────┘
                                 │ CoreFacadePort / DynamicPortBundle (构造注入)
┌────────────────────────────────▼─────────────────────────────┐
│ Layer 1: 领域核心层 (最内，stable + dynamic 双核心)           │
│                                                              │
│  ┌─ Stable Core (季度/年度级变化) ──────────────────────┐    │
│  │  CoreFacadePort = 唯一对外 Facade                     │    │
│  │  ├── PermissionPort (RBAC+ReBAC+ABAC，详见 PERMISSION.md) │
│  │  ├── QuotaPort (tokens + daily_calls + concurrency    │    │
│  │  │            + execution_time 多维度)                │    │
│  │  ├── ConsistencyPort (CAS Lease)                     │    │
│  │  ├── DataModelPort (CRUD + query)                    │    │
│  │  └── EngineServicePort (engine 路由)                 │    │
│  └───────────────────────────────────────────────────────┘    │
│                                                              │
│  ┌─ Dynamic Core (周/日/运行时级变化) ─────────────────┐    │
│  │  DynamicPortBundlePort = 统一端口包                   │    │
│  │  ├── PlanningPort (双态编排：主骨架 + 四级阶梯规划)    │    │
│  │  ├── CollaborationPort (加权共识 + 联邦路由)          │    │
│  │  ├── SemanticPort (复杂度驱动分解 + 记忆检索)          │    │
│  │  └── InterventionPort (三层评估 + 熔断)              │    │
│  │  ├── Replanner S1-S4 (switch/subgraph/rewrite/replan)│    │
│  │  ├── CapabilityGraph (运行时Agent能力图谱+心跳注册)   │    │
│  │  └── PlanMemory (pgvector+内存双后端向量检索)         │    │
│  └───────────────────────────────────────────────────────┘    │
└────────────────────────────────┬─────────────────────────────┘
                                 │ Domain 定义 Port Protocol
┌────────────────────────────────▼─────────────────────────────┐
│ Layer 0: 跨包契约层 (contracts/ + shared/)                    │
│  地基层，被所有层依赖，变化最慢。                               │
│  contracts/ports.py = 跨层 Port Group Protocol                │
└──────────────────────────────────────────────────────────────┘
         │
         ▼
┌──────────────────────┐   ┌──────────────┐   ┌──────────────┐
│ ParadeDB pg18       │   │ SpiceDB      │   │ OPA          │
│ (持久化 + CAS + 事件)│   │ (ReBAC 关系图)│   │ (ABAC 策略)  │
│ pgvector / pg_search │   └──────────────┘   └──────────────┘
└──────────────────────┘        ↑ authz-service 封装 ↑
```

> 各子系统与横向能力的深入设计见独立文档：
> - 代码组织架构（端口-适配器 / 十条铁律）：[PORT_ADAPTER.md](./PORT_ADAPTER.md)
> - 编排：[ORCHESTRATION.md](./ORCHESTRATION.md)
> - 权限：[PERMISSION.md](./PERMISSION.md)
> - 记忆：[MEMORY.md](./MEMORY.md)
> - 知识库 / RAG：[KNOWLEDGE.md](./KNOWLEDGE.md)
> - 可观测性 / 追踪：[OBSERVABILITY.md](./OBSERVABILITY.md)
> - 评测体系：[EVALUATION.md](./EVALUATION.md)

---

## 2. 端口-适配器架构内核（DCPAA）

> 端口-适配器架构的**完整权威设计**已独立成篇，见 [PORT_ADAPTER.md](./PORT_ADAPTER.md)（分层模型 / 双核心拆分 / 端口-适配器落地 / 十条铁律静态检查 / 完整目录结构 / 开发 Checklist）。本节仅保留全景级要点，避免与独立文档重复。

**核心要点**：
- **双核心拆分**：Domain Core 按变化速率拆为 `stable`（季度/年度级，唯一对外 `CoreFacadePort`，6 端口组）与 `dynamic`（周/日/运行时级，4 组 Port 聚合 `DynamicPortBundlePort`）。
- **端口-适配器**：Domain 定义 Port Protocol，Layer 3 适配器层实现入站（FastAPI / CLI / 协议栈）与出站（Postgres / LLM / EventBus / Sandbox）Adapter，通过构造注入完成依赖反转。
- **十条铁律**：由 `architecture_boundary_checker.py` 在编译期静态验证边界（adapter / application 不得直连 domain 内部 service；stable / dynamic 互相隔离；Core 不得反向依赖 contracts 基础设施），CI 门禁强制执行。
- **双层跨层契约源**（非重复，职责分层）：`contracts/ports.py` 是 Layer 2→1 的最小跨层契约（Application / Adapter 可见），`domain/*/ports/*.py` 是 Core 内部完整接口。溯源决策见 [ADR-001-port-protocol-source.md](./ADR-001-port-protocol-source.md)。
- **横切解耦**：CircuitBreaker 状态持久化 / Quota 时钟注入通过 `ClockPort` adapter 和 Redis fallback 解耦。

完整代码目录全景树见 [PORT_ADAPTER.md](./PORT_ADAPTER.md)；十条铁律完整清单、合理豁免路径与 Service 类分级表见 [PORT_ADAPTER.md](./PORT_ADAPTER.md)。

---

## 3. 核心机制

### 3.1 CAS Lease 分布式抢占
PostgreSQL 原子更新实现分布式任务调度：
```sql
UPDATE run
SET status = 'running',
    lease_expires_at = NOW() + INTERVAL '30 seconds',
    owner_worker_id = $1
WHERE id = $2 AND status = 'queued'
```
受影响行数 = 1 → 抢占成功，worker 开始执行；= 0 → 被其他 worker 抢占，跳过。

### 3.2 PG LISTEN/NOTIFY 事件流
```python
await conn.add_listener("run_event", handler)
await conn.execute("NOTIFY run_event, $1", payload_json)
```
Run/DAG/Ingest 全链路事件广播，跨节点实时感知状态变化，零额外消息队列依赖。

### 3.3 Kahn 拓扑排序 + Wave 并行
```python
def build_waves(dag: DagPlan) -> list[list[Node]]:
    indegree = {n.id: len(n.depends_on) for n in dag.nodes}
    waves = []
    while True:
        wave = [nid for nid, d in indegree.items() if d == 0]
        if not wave:
            break
        waves.append(wave)
        for nid in wave:
            for child in dag.children_of(nid):
                indegree[child] -= 1
    return waves
```
每个 wave 内节点完全并行，wave 间严格拓扑依赖。

### 3.4 BoundedCollaboration 加权共识
8 态状态机 + role_weights 角色权重 + 0.6 共识阈值：

| Role | Weight | 说明 |
|------|--------|------|
| validator | 0.4 | 最终校验者 |
| reviewer | 0.3 | 审查者 |
| proposer | 0.2 | 提案者 |
| observer | 0.1 | 观察者 |

### 3.5 UnifiedReconciler 统一恢复
定期扫描三类异常场景：
1. **CAS Lease 过期** → 重入队
2. **Checkpoint 中断** → 从断点恢复
3. **Ingest 队列卡壳** → 重新触发

### 3.6 RunApplicationService 依赖注入入口
```python
@dataclass
class RunApplicationService:
    run_repository: RunRepositoryPort | None = None
    llm_gateway: LLMGatewayPort | None = None
    event_bus: EventBusPort | None = None
    # ... 共 21 个 port 字段
    def ensure(self) -> "RunApplicationService": ...
```
推荐用构造注入或 `deps.ensure()` 自动桥接；老代码 `from deps import xxx` 仍可工作，但新代码应通过 Service 类获取。

### 3.7 LangGraph 实际使用方式
LangGraph (v1.2.16) 用于**编排层 + Agent runtime 层**：

| LangGraph 组件 | 用途 |
|---------------|------|
| `StateGraph` + `Annotated` + reducer | 双态编排内核图（主骨架 + tier3 Swarm `StateGraph(SwarmState)`，含条件边） |
| `Command(goto=list[Send])` | execute 节点并行任务调度 |
| `Send` | 动态派生子任务（支持深度嵌套子编排） |
| `AsyncPostgresSaver` | Checkpoint 持久化（`langgraph.checkpoint.postgres.aio`） |
| `create_react_agent` | ChatbotAgent / SubAgent Agent Runtime 构建 |
| `CompiledStateGraph` | GraphRegistry 图注册中心缓存 |
| `InMemorySaver` / `InMemoryStore` | 开发/测试降级 |

**关键 v1.2 API 要点**：`Command(goto=list[Send])` 必须用 Command 包装；`Annotated[dict, _merge_dict]` / `Annotated[list, _list_extend]` reducer 声明；`Send(node_name, args)` 动态派发。

> 编排架构的完整设计（外层主骨架 + 四级阶梯规划）见 [ORCHESTRATION.md](./ORCHESTRATION.md)。

---

## 4. 协议栈

| 协议 | 版本 | 用途 |
|------|------|------|
| MCP | v1.30+ | Tool/Resource/Prompt 暴露 |
| A2A | latest | Agent 间任务协作 |
| AG-UI | draft | 前端 UI 事件流 |
| AAIF | - | 治理框架 |

### MCP SDK 适配
使用新版构造函数 handler 注册模式（废弃装饰器）：
```python
server = Server("AgentPortCore", version="0.2.0")
server.request_handlers[ListToolsRequest] = list_tools_handler
server.request_handlers[CallToolRequest] = call_tool_handler
```

---

## 5. 部署架构

```
                    ┌──────────────┐
                    │  Nginx / LB  │
                    └──────┬───────┘
                           │
              ┌────────────┼────────────┐
              ▼            ▼            ▼
        ┌──────────┐ ┌──────────┐ ┌──────────┐
        │ API Node │ │ API Node │ │ API Node │
        │ (FastAPI)│ │ (FastAPI)│ │ (FastAPI)│
        └────┬─────┘ └────┬─────┘ └────┬─────┘
             │            │            │  HTTP (决策缓存)
             │            │            ▼
             │            │      ┌───────────────┐
             │            │      │ authz-service │ :5052
             │            │      │ (RBAC→ReBAC→  │
             │            │      │   ABAC 管线)  │
             │            │      └───┬───────┬───┘
             │            │     SpiceDB│       │OPA
             │            │      :8443 │       │:8181
             ▼            ▼            ▼       ▼
        ┌────┴────────────┴────────────┴───────────┐
        │         PostgreSQL (主库实例)             │
        │  ├── agentportcore  (引擎表 + pgvector/pg_search)│
        │  ├── product_a      (产品表)             │
        │  ├── langfuse       (可观测)             │
        │  └── spicedb        (ReBAC 关系图数据)   │
        └────┬────────────┬────────────┬──────────┘
             │            │            │
        ┌────┴─────┐ ┌────┴─────┐ ┌────┴─────┐
        │ Worker 1 │ │ Worker 2 │ │ Worker N │
        │ (CAS 抢占)│ │ (CAS 抢占)│ │ (CAS 抢占)│
        └──────────┘ └──────────┘ └──────────┘

        辅助：Redis（缓存/熔断同步/限流） · MinIO/对象存储 · Sandbox
```

> 默认 `permission_adapter_impl=postgres` 时 authz-service / SpiceDB / OPA 非必需（关系直接存 PG 本地计算）；切到 `authz_service` 模式后启用全栈，详见 [PERMISSION.md](./PERMISSION.md) §9。生产部署 Runbook 见 [deployment.md](./deployment.md)。

---

## 6. 技术栈（实际已安装版本）

| 域 | 选型 | 已安装版本 |
|----|------|-----------|
| 语言 | Python 3.14.6 / TypeScript | Python 3.14.6 / TS 5.6.3 |
| 后端框架 | FastAPI + LangGraph + LangChain | FastAPI 0.115 / LangGraph 1.2.16 / LangChain 1.3 |
| 数据库 | ParadeDB pg18 | ParadeDB pg18 (内置 pgvector 兼容层 + pg_search) |
| 授权（可选） | SpiceDB + OPA | authzed/spicedb v1.57.1 / openpolicyagent/opa 1.23.0（阿里云镜像 `bylaliyun/spicedb:v1.57.1` / `bylaliyun/opa:1.23.0`） |
| ORM | SQLAlchemy 2.0 async | 2.0 |
| 包管理 | uv workspace (backend) / pnpm workspaces (frontend) | uv 最新 / pnpm 最新 |
| 异步 | asyncpg / httpx / sse-starlette | asyncpg 0.30 / httpx 0.27 |
| Agent SDK | MCP / A2A / Deep Agents | MCP 1.30 / DeepAgents v0.7.29 |
| 可观测性 | OpenTelemetry / Prometheus / Langfuse | - |
| 前端 | Vue 3 + Element Plus + Pinia | Vue 3.5.13 |

---

## 7. 输入输出结构化契约

重构后所有跨边界数据均通过强类型模型（Pydantic BaseModel / dataclass）传递，替代松散 `dict[str, Any]`。

### RunInputPayload — 统一输入负载
`domain/entities/run_input.py`（Pydantic BaseModel）：
```python
class RunInputPayload(BaseModel):
    message: str = ""                         # 用户原始消息
    agent_context: dict[str, Any] = {}        # Agent 上下文
    content_blocks: list[dict[str, Any]] = [] # 多模态内容块
    multimodal_summary: str = ""              # 多模态摘要
```
提供 `from_dict` / `to_dict`，以及 `query`、`plan_type` 便捷属性。

### ContentBlock — 多模态内容块
`domain/entities/content_block.py`（dataclass）：
```python
@dataclass
class ContentBlock:
    type: str                          # text / image / audio / video / file
    storage_url: str | None = None
    mime: str | None = None
    text: str | None = None
    metadata: dict | None = None
```
提供 `from_text`、`image` 工厂与 `to_dict`。

### TaskSpec / TaskPlan — 强类型规划模型
`planning/models.py`（Pydantic BaseModel，内置校验）：
```python
class TaskSpec(BaseModel):
    task_id: str; description: str; agent_slug: str
    depends_on: list[str] = []; can_parallel: bool = True
    expected_output: str | None = None
    tool: str | None = None; tool_args: dict[str, Any] | None = None

class TaskPlan(BaseModel):
    tasks: list[TaskSpec]          # 1-20 个
    synthesis_task_id: str
    reasoning: str                 # <300 字
```
内置校验器：`unique_task_ids` / `depends_on_refs_exist` / `no_cyclic_dependency`。

### Run 实体集成
`domain/entities/run.py`：`input_payload` 存原始 dict，`Run.parsed_input` 解析为 `RunInputPayload`；输出含 `output_preview` / `execution_history` / `manifest`（含 content_blocks 结构化输出）。兼顾存储灵活性与类型安全。

---

## 8. 多 Agent 融合执行模型（ExecutionMode Fusion）

> 融合 Agent 方案：主-子隔离(①) + 平级黑板(②) + 联邦(④) + Handoff(⑥) → 统一 ExecutionMode 抽象。五种模式作为 DagNode 的可插拔执行策略，由 ExecutionModeAssigner 根据 AgentManifest 能力自动推荐。

### 领域实体
| Entity | 文件 | 说明 |
|--------|------|------|
| `ExecutionMode` | `domain/entities/execution_mode.py` | 五模式枚举：ISOLATED / COLLABORATIVE / FEDERATED / HANDOFF / CONDITIONAL |
| `ExecutionModeConfig` | 同上 | 每种模式默认约束（工具策略/并行度/sandbox 需求等） |
| `BaseContext` | `domain/entities/context.py` | 骨架配置 Schema，`configurable()` 装饰器支持 UI 驱动表单 |
| 共享可见性（ShareScope） | `agents/instance_selector.py` + `infrastructure/postgres/permission_adapter.py` | AgentConfigInstance 可见范围 scope=private/group/tenant/public；group 主体数据源自 `group_members`（SCIM 同步或管理台 `/v1/iam/groups` 写入，后者写 PG 后自动同步 SpiceDB 关系边），适配器内部展开祖先链递归继承，可见性统一经 PermissionPort 判定（原 `domain/entities/share.py` 与 department 维度已下线）；ABAC 约束经 `/v1/iam/abac/*` 运行时热管理 |
| `AgentConfigInstance` | `domain/entities/agent.py` | 骨架+配置覆盖+权限 = 用户级实例，一个骨架派生多实例 |

### 增强实体
- **AgentManifest**：新增 `context_schema_slug` / `default_config` / `supported_execution_modes` / `is_subagent_capable`
- **DagNode**：新增 `config_instance_id` / `execution_mode` / `execution_mode_config` / `input_mapping` / `output_key` / `verify_by` / `condition_expr` / `thread_id`，`resolved_mode_config` 属性
- **DagSession**：新增 `parent_run_id` / `node_thread_ids` / `replan_round`，`all_waves_done()` 方法

### 领域端口与服务
| Port / Service | 文件 | 说明 |
|----------------|------|------|
| `AgentConfigInstancePort` | `domain/ports/agent_config_instance.py` | 配置实例 CRUD + ACL 过滤 + 默认实例 + 乐观锁（`expected_version` / `AgentConfigVersionConflictError`） |
| `AgentConfigService` | `application/use_cases/agent_config_service.py` | 配置实例 Use Case |
| `QueuePort` | `domain/ports/queue.py` | 三种排队策略（enqueue/reject/steer） |
| `ContextRegistryPort` | `domain/ports/context_registry.py` | BaseContext 子类动态注册 |
| `SubagentExecutor` | `domain/dynamic/services/subagent_executor.py` | ISOLATED 模式执行器，确定性 child_thread_id（OCC 幂等）+ 工具裁剪 + 禁止嵌套 |
| `ExecutionModeAssigner` / `DagPlanBuilderV2` | `domain/dynamic/services/dag_plan_builder_v2.py` | 自动分配 ExecutionMode + input/output 自动连线 |
| `ConditionalExpressionEvaluator` | `domain/dynamic/services/conditional_expr_engine.py` | AST 白名单安全求值器，`condition_expr` 专用 |
| `DagExecutorV2` | `domain/dynamic/services/dag_exec_v2.py` | 五模式路由的统一 DAG 执行引擎 |
| `HandOffSerializer` | `domain/dynamic/services/handoff_serializer.py` | HANDOFF 上下文序列化（JSON + 幂等 handoff_id + schema_version v1） |
| `ExecutionModeValidator` | `domain/dynamic/services/execution_mode_validator.py` | `supported_execution_modes` 合法性校验（3 组互斥对）+ 运行时前驱校验 |

### 基础设施实现
> **统一可用性检测**：所有 postgres repo 走 SQLAlchemy + `db_manager`，SQLite URL 天然可用；PG URL socket 不通则 repo 内部 fallback 内存实现。统一入口 `DatabaseManager.is_available(timeout=1.0)`。
>
> **DatabaseManager 单例 + 环境变量优先级**：`__new__` 确保全局唯一 SQLAlchemy engine；优先级 `AGENTPORTCORE_DB_URL` > `AGENTPORTCORE_DATABASE_URL` > `DATABASE_URL` > Settings 默认值。生产通常不显式设置任何 `AGENTPORTCORE_` 前缀变量，直接用 `DATABASE_URL`；测试 fixture 同时设三个 key 强制走 `sqlite+aiosqlite://` 内存库。
>
> **Schema 初始化双层架构**（`ensure_initialized`）：
> 1. **Alembic upgrade head** — 覆盖核心表（sessions, knowledge_bases, tenants, plans, agent_config_instances, agent_memory_entries 等）；每个 migration 自带 pgvector / pg_search graceful fallback（扩展缺失时跳过，不阻断链）；`env.py` 零业务导入
> 2. **SQLAlchemy create_all()** — Alembic 后始终执行（幂等），补齐未被 Alembic 覆盖的表（messages, users, projects, conversations, agent_runs 等）；create_all 前检测 pgvector 缺失，将 `Vector(dim)` 列降级为 `FLOAT ARRAY`。生产推荐 ParadeDB pg18，降级仅在标准 Postgres 容器触发

| 实现 | 文件 | 说明 |
|------|------|------|
| `PostgresAgentConfigInstanceRepo` | `infrastructure/postgres/agent_config_instance_repository.py` | 生产级持久化，`DatabaseManager.is_available()` 探测 + 自动降级 InMemory，JSONB SharePolicy，OCC 乐观锁 |
| `InMemoryAgentConfigInstanceRepo` | `infrastructure/repo/in_memory_agent_config_instance_repo.py` | 开发/测试/单机 |
| `agent_config` Router | `server/routers/agent_config.py` | POST/GET/PUT/DELETE agent-configs + list-visible ACL + resolve-context |

### 融合方案核心设计原则
1. **五种模式统一抽象**：所有 DagNode 都有 `execution_mode`，执行时按模式路由到不同 run_handler
2. **骨架-实例分离**：AgentManifest 是骨架，AgentConfigInstance 是用户级实例，`resolve_context` 时合并配置覆盖
3. **OCC 幂等 child_thread_id**：`SubagentExecutor.compute_child_thread_id(parent, node_id, tool_call_id)` → SHA256 取前 24 位
4. **工具策略三种**：inherit（默认）/ blocklist（默认屏蔽敏感工具）/ allowlist（白名单）
5. **权限校验三元组**：`(user_id, created_by_run_id, run_id)` 防越权嵌套
6. **声明式 configurable()**：`AgentManifest.default_config` + `AgentConfigInstance.config_overrides` 合并生成最终 Context，支持 role 过滤敏感字段

---

## 9. 运行时增强能力

### DeepAgents 真集成
`deepagents_adapter.py` 调用 `create_deep_agent` 构建 LangGraph CompiledStateGraph；模型自动选择（Settings langchain 原生 provider 白名单）；标记 `async_remote: true` 的 agent 自动注册 `AsyncSubAgentMiddleware`，在远程 Agent Protocol 服务器上作为后台任务执行（launch/check/update/cancel）；全链路 fallback：无 LLM 配置 / 超时 / SDK 异常 → LangGraph Wave 并行。

### Swarm Handoff ACL
`SwarmRouter` 新增 `HandoffPolicy`（allow/deny 白名单/黑名单），每 agent 注册时可指定 `handoff_policy`，运行时 ACL 校验 handoff 目标，`is_handoff_allowed()` 公开 API 支持动态策略。

### GraphRegistryBackend
`GraphRegistry` 新增 `GraphRegistryBackend` 抽象（`invalidate_key` / `invalidate_agent` / `invalidate_all`），默认 `_InMemoryBackend` 空实现，多 worker 部署时注入 Redis/PG backend 同步失效通知；`invalidate()` 改为 async，支持 `(agent_id, context_hash)` 双重粒度失效。根目录 `langgraph.json` 为 LangGraph Platform 标准部署入口，指向 GraphRegistry。

### PgCheckpoint Janitor
`pg_backend.py` 内置 janitor 循环：TTL 过期淘汰 + 旧版本淘汰 + 软删除清理，`start_janitor_loop()` 后台协程自动维护 checkpoint 表。

### LLM 重规划
`dag_exec.py` 中 `handle_node_failure_with_replan`：节点失败时调用 `llm_replan.py` 重新规划 DAG。

---

## 10. 架构树形图

```
AgentPortCore（契约优先的双核心端口-适配器架构 CFDCPAA）
│
├── Layer 0  跨包契约层  contracts/ + shared/  （地基层，变化最慢）
│
├── Layer 1  领域核心层  domain/  （stable + dynamic 双核心）
│   ├── stable/    CoreFacadePort（Permission/Quota/Consistency/DataModel/EngineService）
│   └── dynamic/   DynamicPortBundlePort（Planning/Collaboration/Semantic/Intervention）
│
├── Layer 2  应用门面层  application/use_cases/
│   └── 双态编排主骨架 + 四级阶梯规划（见 ORCHESTRATION.md）
│
├── Layer 3  适配器层
│   ├── 入站：server/（FastAPI + 14 Router，含 iam 权限管理面）· adapters/ · interfaces/
│   ├── 出站：infrastructure/（postgres/event_bus/knowledge/llm_gateway/checkpoint/...）
│   ├── 协议：protocol/（MCP / A2A / AG-UI）
│   ├── Agent：agents/（含 memory/ 六层认知记忆，见 MEMORY.md）
│   └── 独立服务：authz_service/（授权决策，见 PERMISSION.md）
│
├── Layer 4  产品消费层  apps/product_a/ · frontend/
│
├── 独立文档
│   ├── 端口-适配器 → PORT_ADAPTER.md     契约优先双核心端口-适配器架构（双核心拆分 + 十条铁律）
│   ├── 编排 → ORCHESTRATION.md   双态编排（主骨架 + 四级阶梯规划）
│   ├── 权限 → PERMISSION.md      RBAC + ReBAC + ABAC + 独立授权服务 + IAM 管理面
│   ├── 记忆 → MEMORY.md          六层认知记忆 + CognitiveMemoryOrchestrator
│   ├── 知识库 → KNOWLEDGE.md     ParadeDB 多策略 RAG 管道
│   ├── 可观测性 → OBSERVABILITY.md  OTel 全链路追踪 + Metrics + SLO + 告警
│   └── 评测 → EVALUATION.md      三层评测集体系 + 17 维官方框架能力评分
│
└── 底座
    ├── ParadeDB pg18（pgvector + pg_search + pg_trgm）+ RLS 行级隔离
    ├── SpiceDB（ReBAC）+ OPA（ABAC）— authz-service 封装，可选
    ├── Redis（缓存/熔断/限流）· MinIO/对象存储 · Sandbox
    └── 可观测：OTel + Prometheus + Langfuse
```