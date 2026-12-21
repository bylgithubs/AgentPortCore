# AgentPortCore

> 分布式多 Agent 编排平台 — **唯一编排架构：双态编排（DualState Orch）**，代码组织采用 **契约优先的双核心端口-适配器架构（CFDCPAA）**，运行时配套 **六层认知记忆**、**RBAC + ReBAC + ABAC 组合权限** 与 **ParadeDB 多策略 RAG 知识库**，所有跨边界数据走强类型结构化契约，PostgreSQL 单库承担持久化 + CAS Lease + LISTEN/NOTIFY。

## 📚 文档索引

> 五大核心子系统已各自独立成篇，README 仅作精简总览 + 架构树形图，深入设计请跳转对应文档。

| 文档 | 读者 | 内容 |
|------|------|------|
| **[README.md](./README.md)** | 所有人 | 项目总览、特性地图、快速启动（本文档） |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 所有开发者 | 项目架构全景：核心机制 / 协议栈 / 部署 / 技术栈 / I-O 契约 / ExecutionMode |
| [docs/PORT_ADAPTER.md](docs/PORT_ADAPTER.md) | 架构师 / 资深后端 | 契约优先的双核心端口-适配器：分层模型 / 双核心 / 端口-适配器 / 十条铁律 |
| [docs/ORCHESTRATION.md](docs/ORCHESTRATION.md) | 后端 / 架构师 | 双态编排：外层主骨架 + 四级阶梯规划 + 执行分流 + 状态机 |
| [docs/PERMISSION.md](docs/PERMISSION.md) | 后端 / 安全 | RBAC + ReBAC + ABAC 组合权限 + 独立授权服务 + IAM 管理面 |
| [docs/MEMORY.md](docs/MEMORY.md) | 后端 | 六层认知记忆 + CognitiveMemoryOrchestrator + 质量安全流水线 |
| [docs/KNOWLEDGE.md](docs/KNOWLEDGE.md) | 后端 | RAG / 知识库：ParadeDB 多策略检索管道 |
| [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md) | 后端 / SRE | 可观测性与追踪体系（OTel / Metrics / SLO / 告警） |
| [notes/eval/20261209-7-eval.md](notes/eval/v1/20261209-7-eval.md) | 后端 / QA | 四层防护评测体系 + 追踪-评测一体化（v4 Experiment 统一测量 + 本地阈值决策 + 降级逃生） |
| [docs/ARCHITECTURE_QUICKSTART.md](docs/ARCHITECTURE_QUICKSTART.md) | 新入职者 | 5 分钟快速理解架构 |
| [docs/deployment.md](docs/deployment.md) | SRE / 运维 | 生产部署 Runbook、K8s Helm、DB Migration |
| [docs/ADR-001-port-protocol-source.md](docs/ADR-001-port-protocol-source.md) | 架构师 | 端口协议源码溯源决策记录 |
| [docs/unique-features.md](docs/unique-features.md) | 产品/客户 | 独有特性列表 |
| [docs/sandbox-api.md](docs/sandbox-api.md) | Sandbox 开发者 | 沙箱 API 规范 |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | 所有人 | 版本迭代记录 |
| [docs/openapi.json](docs/openapi.json) | API 消费者 | OpenAPI 3.0 规范 |

---

### 架构命名

| 层级 | 名称 | 场景 |
|------|------|------|
| **唯一编排架构** | 双态编排 / DualState Orch | 项目唯一编排架构，正式文档、对外表述 |
| **代码结构** | 契约优先的双核心端口-适配器架构 / CFDCPAA | 代码分层组织（stable + dynamic 双核心域 + 端口-适配器），非编排架构名 |

> 端口-适配器架构（Ports and Adapters Architecture）由 Alistair Cockburn 于 2005 年提出：核心域居中定义 Port 协议，外围各方向由 Adapter 实现对接。本项目 Domain Core 按变化速率拆分为 stable + dynamic 双核心，是对经典端口-适配器架构的核心增强；该结构用于代码组织，项目的编排架构统一为「双态编排（DualState Orch）」。

### 术语与缩写

本文档英文名词统一遵循「先展示英文全称，再使用缩写」：各缩写的英文全称首次出现于下表（编排架构「双态编排 / DualState Orch」、代码结构 CFDCPAA 见上一节），正文随后使用缩写。

| 缩写 | 英文全称 | 中文说明 |
|------|---------|---------|
| A2A | Agent-to-Agent | Agent 间协作协议 |
| AAIF | Agent AI Foundation | Agent AI 基金会（协议治理框架） |
| ABAC | Attribute-Based Access Control | 基于属性的访问控制 |
| ACL | Access Control List | 访问控制列表 |
| ADR | Architecture Decision Record | 架构决策记录 |
| AG-UI | Agent-User Interaction | Agent 与用户交互协议 |
| API | Application Programming Interface | 应用程序编程接口 |
| BFF | Backend For Frontend | 服务于前端的后端 |
| CAS | Compare-And-Swap | 比较并交换（并发原语） |
| CI/CD | Continuous Integration / Continuous Delivery | 持续集成 / 持续交付 |
| CLI | Command Line Interface | 命令行界面 |
| CRUD | Create, Read, Update, Delete | 增删改查 |
| DAG | Directed Acyclic Graph | 有向无环图 |
| DDD | Domain-Driven Design | 领域驱动设计 |
| DI | Dependency Injection | 依赖注入 |
| DTO | Data Transfer Object | 数据传输对象 |
| HITL | Human-In-The-Loop | 人在回路 |
| HTTP | HyperText Transfer Protocol | 超文本传输协议 |
| JSON | JavaScript Object Notation | 轻量级数据交换格式 |
| JWT | JSON Web Token | 基于 JSON 的访问令牌 |
| K8s | Kubernetes | 容器编排系统 |
| KB | Knowledge Base | 知识库 |
| LB | Load Balancer | 负载均衡器 |
| LLM | Large Language Model | 大语言模型 |
| MCP | Model Context Protocol | 模型上下文协议 |
| OCC | Optimistic Concurrency Control | 乐观并发控制 |
| OCR | Optical Character Recognition | 光学字符识别 |
| OPA | Open Policy Agent | 开放策略代理（ABAC 引擎） |
| ORM | Object-Relational Mapping | 对象关系映射 |
| OTel | OpenTelemetry | 可观测性标准（Trace / Metrics / Logs） |
| PG | PostgreSQL | 关系型数据库 |
| PII | Personally Identifiable Information | 个人身份信息 |
| RAG | Retrieval-Augmented Generation | 检索增强生成 |
| RBAC | Role-Based Access Control | 基于角色的访问控制 |
| ReBAC | Relationship-Based Access Control | 基于关系的访问控制 |
| REST | Representational State Transfer | 表述性状态转移 |
| RLS | Row Level Security | 行级安全隔离 |
| SDK | Software Development Kit | 软件开发工具包 |
| SLA | Service Level Agreement | 服务等级协议 |
| SSE | Server-Sent Events | 服务器推送事件 |
| TTL | Time To Live | 生存时间 |
| URL | Uniform Resource Locator | 统一资源定位符 |
| UTC | Coordinated Universal Time | 协调世界时 |

---

## 一、项目架构 — 契约优先的双核心端口-适配器（CFDCPAA）

> 代码组织架构的完整设计见 [docs/PORT_ADAPTER.md](docs/PORT_ADAPTER.md)（分层模型 / 双核心 / 端口-适配器 / 十条铁律）；项目架构全景（核心机制 / 协议栈 / 部署 / 技术栈 / I-O 契约 / ExecutionMode）见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。本节为精简总览。

代码组织采用契约优先的双核心端口-适配器架构：Layer 0-4 严格分层，Domain Core 按变化速率拆分为 **stable**（季度/年度级，唯一对外 Facade）与 **dynamic**（周/日/运行时级，4 组 Port 聚合 Bundle）双核心，由 `architecture_boundary_checker.py` 十条铁律在 CI / pre-commit 静态强制边界。

```
AgentPortCore（契约优先的双核心端口-适配器架构 CFDCPAA）
│
├── Layer 0  跨包契约层  contracts/ + shared/  （地基层，变化最慢）
│     contracts/ports.py = 跨层 Port Group Protocol；先定义 Protocol 再实现 Adapter
│
├── Layer 1  领域核心层  domain/  （stable + dynamic 双核心，最内）
│   ├── stable/    CoreFacadePort（Permission / Quota / Consistency / DataModel / EngineService / ToolRisk）
│   └── dynamic/   DynamicPortBundlePort（Planning / Collaboration / Semantic / Intervention）
│
├── Layer 2  应用门面层  application/
│   ├── deps.py             DI 工厂（Application 层唯一 Service 访问入口）
│   └── use_cases/          双态编排主骨架 + 四级阶梯规划（见 ORCHESTRATION.md）
│
├── Layer 3  适配器层
│   ├── 入站：server/（FastAPI + 14 Router，含 iam 权限管理面）· adapters/ · interfaces/
│   ├── 出站：infrastructure/（postgres / event_bus / knowledge / llm_gateway / checkpoint / authz / ...）
│   ├── 协议：protocol/（MCP / A2A / AG-UI）
│   ├── Agent：agents/（含 memory/ 六层认知记忆，见 MEMORY.md）
│   └── 独立服务：authz_service/（授权决策，见 PERMISSION.md）
│
├── Layer 4  产品消费层  apps/product_a/ · frontend/
│
├── 四大子系统（独立文档）
│   ├── 编排 → ORCHESTRATION.md   双态编排（主骨架 + 四级阶梯规划）
│   ├── 权限 → PERMISSION.md      RBAC + ReBAC + ABAC + 独立授权服务 + IAM 管理面
│   ├── 记忆 → MEMORY.md          六层认知记忆 + CognitiveMemoryOrchestrator
│   └── 知识库 → KNOWLEDGE.md     ParadeDB 多策略 RAG 管道
│
└── 底座
    ├── ParadeDB pg18（pgvector + pg_search + pg_trgm）+ RLS 行级隔离
    ├── SpiceDB（ReBAC）+ OPA（ABAC）— authz-service 封装，可选
    ├── Redis（缓存/熔断/限流）· MinIO/对象存储 · Sandbox
    └── 可观测：OTel + Prometheus + Langfuse
```

### Layer 编号约定（数字越小越基础，Layer 0 = 地基）

| Layer | 名称 | 物理目录 | 变化速率 | 铁律约束 |
|-------|------|---------|---------|---------|
| **4** | 产品消费层 | `apps/product_a/`、`frontend/` | 产品级 | 铁律不约束 |
| **3** | 适配器层 | `server/`、`agents/`、`interfaces/`、`infrastructure/`、`protocol/`、`orchestrator/`、`planning/` | 技术栈级 | Rule 1-3 |
| **2** | 应用门面层 | `application/` | 业务流级 | Rule 4-6 |
| **1** | 领域核心层 | `domain/stable/`、`domain/dynamic/`、`domain/ports/`、`domain/entities/` | stable=季度, dynamic=周/日 | Rule 7-9 |
| **0** | 跨包契约层 | `contracts/`、`shared/` | 跨包级（最慢） | Rule 10 |

依赖方向：`Layer 4 → 3 → 2 → 1 → 0`（单调递减）。完整目录结构、端口-适配器落地与十条铁律细则见 [docs/PORT_ADAPTER.md](docs/PORT_ADAPTER.md)；核心机制（CAS Lease / LISTEN-NOTIFY / Kahn Wave / 加权共识 / 统一恢复）与部署架构见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

---

## 二、编排架构 — 双态编排（DualState Orch）

> 完整设计见 [docs/ORCHESTRATION.md](docs/ORCHESTRATION.md)。

「双态」= **静态确定态**（外层固定 Workflow 外壳 + PlanMemory 缓存 + 固定 DAG 模板）+ **动态自主态**（Swarm 多 Agent 自主规划），由 `build_plan_tiered` 四级阶梯规划按需切换、模板优先、Swarm 兜底；外层 Workflow-Led 主骨架（`trigger → plan → security_gate → approval → execute → closure`）对两种内核路径统一收口。核心原则：优先确定态（缓存/模板，低延迟可审计），仅当确定态不适用时放权动态态，动态态失败再兜底回确定态 —— 保证「规划永不失败」。

```
双态编排（Dual-State Orchestration）
│
├── 外层主骨架（固定 6 节点，确定态）
│   └── application/use_cases/main_skeleton_runner.py :: MainSkeletonRunner
│         skeleton_order = [trigger, plan, security_gate, approval, execute, closure]
│         ├── trigger        初始化 + flow_id 绑定
│         ├── plan           澄清(可选) → ModelRouter → build_plan_tiered
│         ├── security_gate  四层安全闸门（orchestrator/security_gate.py）
│         ├── approval       HITL 人工审批（hitl_service.py）
│         ├── execute        按 plan_source 分流执行
│         └── closure        记忆固化 + PlanMemory 写入 + 终态事件
│         ── 短路：SkeletonShortCircuit（too_vague / approval_rejected / cancel）
│
├── 内核阶梯规划（动态裁决确定态/动态态）
│   └── application/use_cases/dag_plan.py :: build_plan_tiered
│         ├── tier1  PlanMemory 缓存命中 ──► source="plan_memory"   [确定态]
│         ├── tier2  固定 DAG 模板（模板优先）──► source="fixed_template" [确定态]
│         ├── tier3  Swarm 多 Agent 自主 ──► source="swarm" [动态态]
│         └── tier4  强制固定模板保底 ──► source="fixed_template" + warnings [确定态]
│
├── 确定态组件
│   ├── domain/dynamic/services/plan_memory.py   PlanMemory（pgvector/内存双后端）
│   ├── domain/dynamic/services/dag_plan_builder_v2.py  固定模板编译
│   └── application/dag_executor.py :: DagExecutor  Kahn wave 并行执行
│
├── 动态态组件
│   ├── SwarmAgent（agents/）  StateGraph(SwarmState) 自主规划
│   ├── domain/dynamic/services/tiered_blackboard.py  多 Agent 黑板协作
│   └── domain/dynamic/services/capability_graph.py   Agent 能力图谱 + 心跳
│
├── 协作与重规划
│   ├── BoundedCollaboration（加权共识 8 态状态机）
│   ├── Replanner S1-S4（switch/subgraph/rewrite/replan）
│   └── FederationRouter（跨节点联邦路由）
│
├── 运行时与恢复
│   ├── LangGraph StateGraph + Command(goto=list[Send]) + Send 动态派发
│   ├── AsyncPostgresSaver  checkpoint 持久化
│   ├── UnifiedReconciler  异常恢复（Lease 过期 / checkpoint 中断 / 队列卡壳）
│   └── orchestrator/time_travel.py  时间旅行回溯
│
└── 事件与可观测
    ├── PG LISTEN/NOTIFY  全链路事件广播
    ├── AG-UI  前端事件流（ag_ui.py）
    └── OTel  全链路 Span（每个骨架节点一个 span）
```

固定模板按复杂度生成拓扑（`build_plan_from_query`）：**L1** `[main]` 单节点直跑；**L2** `step1 → step2`；**L3** `analyze → implement → integrate`；**L4** `plan → analyze → implement_a ∥ implement_b → integrate`。复杂度由 `ComplexityEvaluator` 评估驱动，编译期 `LatencyEstimator` 超 SLA 阈值自动降级到更简模板，运行期 SLA 超时降级为 L1 并标记 `degraded`。完整节点职责表、执行分流、Run 状态机与关键开关见 [docs/ORCHESTRATION.md](docs/ORCHESTRATION.md)。

---

## 三、权限系统 — RBAC + ReBAC + ABAC 组合授权

> 完整设计见 [docs/PERMISSION.md](docs/PERMISSION.md)。

权限系统重构为 **RBAC + ReBAC + ABAC 组合授权**，并新增独立授权服务 `authz-service`（FastAPI :5052）与独立权限管理面（IAM，`/v1/iam` + 前端 `PermissionManagement.vue`）。业务层统一通过 `PermissionPort`（`domain/ports/acl.py`）访问，底层适配器可在 `postgres`（默认，关系存 PG 本地计算）/ `authz_service`（全栈 SpiceDB + OPA）/ `memory`（测试）三种模式间切换。

决策管线为 **RBAC → ReBAC → ABAC** 顺序判定、fail-close：RBAC 负责系统/租户角色与资源级功能矩阵；ReBAC（SpiceDB）负责组继承、资源层级、Agent 委托等关系型权限；ABAC（OPA Rego）负责风险画像、资源密级、MFA 校验等动态属性约束。数据层纵深防御：10 张表 `FORCE ROW LEVEL SECURITY` + 审计哈希链（`chain_hash`）。

```
权限系统（RBAC + ReBAC + ABAC）
│
├── 契约层（端口，业务唯一入口）
│   └── domain/ports/acl.py :: PermissionPort
│         ├── authorize(resource_type, resource_id, uid, action, tenant_id, group_ids)
│         ├── get_user_resource_access(uid, resource_type, tenant_id)
│         └── filter_readable(...)
│
├── 适配器实现层（permission_adapter_impl 切换）
│   ├── infrastructure/postgres/permission_adapter.py :: PostgresPermissionAdapter   [默认]
│   ├── infrastructure/authz/authz_service_adapter.py :: AuthzServiceAdapter
│   └── infrastructure/authz/memory_adapter.py :: MemoryPermissionAdapter           [测试]
│
├── 决策模型
│   ├── RBAC   domain/value_objects/roles.py
│   │         ├── SYSTEM_ACTION_ROLES（system:* 动作矩阵）
│   │         ├── RESOURCE_ROLE_PERMISSIONS（owner/member/viewer → 动作）
│   │         └── ROLE_RANK（super_admin>ops>support>owner>member>viewer）
│   ├── ReBAC  infrastructure/authz/schema.py (SPICEDB_SCHEMA) + SpiceDB
│   │         ├── 资源：tenant/project/kb(→knowledge_base)/agent_instance/tool/skill/sandbox/mcp/minio
│   │         ├── 主体：user / group#inherited_member / tenant#member / agent
│   │         ├── 推理：组祖先链递归 + project→资源继承 + agent 直通 + 工具/技能穿透
│   │         └── 客户端：infrastructure/authz/spicedb_client.py
│   └── ABAC   infrastructure/authz/schema.py (OPA_POLICY, rego.v1) + OPA
│             ├── 模式：off / log_only / enforce
│             ├── 风险画像：infrastructure/authz/risk_profile.py
│             └── 客户端：infrastructure/authz/opa_client.py
│
├── 独立授权服务 authz_service/  :5052
│   ├── app.py      FastAPI 路由 + lifespan（写 schema / 推策略 / 全量同步）
│   ├── service.py  AuthzService 决策管线（RBAC→ReBAC→ABAC，fail-close）
│   ├── sync.py     full_sync_to_spicedb（PG 关系 → SpiceDB tuples）
│   └── user_resolver.py  PG 身份解析
│
├── 管理面（独立权限管理）server/routers/iam.py  /v1/iam
│   ├── 权限授予/撤销/查询  /permissions · /users/{uid}/access · /check
│   ├── 组管理              /groups（SCIM 同步 + 祖先链继承）
│   └── ABAC 热管理         /abac/policy · /abac/mode · /abac/risk-profiles · /abac/classification
│   前端：admin-console/src/views/PermissionManagement.vue
│
├── 横切配套
│   ├── infrastructure/authz/cache.py + cache_invalidation.py   决策缓存与失效
│   ├── infrastructure/authz/delegation.py                      委托模式封装
│   ├── infrastructure/authz/audit.py                           授权审计
│   ├── infrastructure/authz/user_sync.py                       用户/组同步
│   ├── infrastructure/authz/token_revocation.py                令牌撤销
│   └── infrastructure/authz/skill_authz.py                     技能授权
│
└── 纵深防御（数据层，与授权互补）
    ├── PG RLS（10 张表 FORCE ROW LEVEL SECURITY，connection.py SET app.tenant_id）
    └── 审计哈希链（audit_logger.py chain_hash）
```

完整 SpiceDB Schema、OPA Rego 策略、委托模式、部署架构（docker-compose）与灰度切流见 [docs/PERMISSION.md](docs/PERMISSION.md)。

---

## 四、记忆系统 — 六层认知记忆架构

> 完整设计见 [docs/MEMORY.md](docs/MEMORY.md)。

采用 **六层认知记忆架构**（core / semantic / episodic / procedural / session / working，按持久性递减），由 `CognitiveMemoryOrchestrator`（`agents/memory/orchestrator.py`）统一协调读写，按 Agent 角色（planner / executor / coder / analyst / default）差异化配置各层读写开关、检索优先级与 token 预算。编排层通过 `MemoryOrchestrationPort`（`domain/ports/memory_orchestration.py`）访问，不直连实现，旧 `use_cases/memory_service.py` 门面已删除。

```
记忆系统（六层认知记忆）
│
├── 端口与入口
│   ├── domain/ports（MemoryOrchestrationPort）—— 编排层唯一契约
│   └── agents/memory/port_adapter.py :: MemoryOrchestrationAdapter
│         └── 委托 ──► orchestrator.py :: cognitive_orchestrator（单例）
│
├── CognitiveMemoryOrchestrator（统一协调器）
│   ├── 新 API：get_core_memory / build_context / active_search
│   │          active_update_memory / consolidate_after_run
│   ├── 兼容 API：pre_run_boost / post_run_consolidation / store_memory
│   └── AGENT_MEMORY_POLICY（按 agent_slug 差异化可访问层）
│         default / planner / executor / coder / analyst
│
├── 六层存储
│   ├── ① Core 核心记忆      semantic_store.py :: SemanticMemoryStore.get_core_memory
│   ├── ② Semantic 语义记忆  semantic_store.py :: SemanticMemoryStore（expires_at/confidence）
│   ├── ③ Episodic 情景记忆  episodic_store.py :: EpisodicMemoryStore
│   ├── ④ Procedural 程序记忆 procedural_store.py :: ProceduralMemoryStore
│   ├── ⑤ Session 会话记忆   session_memory.py :: SessionMemoryService（摘要+近期消息）
│   └── ⑥ Working 工作记忆   working_memory.py :: WorkingMemory + WorkingMemoryAssembler
│
├── 检索
│   └── retrieval.py :: HybridRetriever（跨层混合检索，共享 ParadeDB pgvector）
│         └── RetrievalResult（memory_type / score）
│
├── 质量与安全流水线（写入前/巩固时）
│   ├── poisoning_guard.py   投毒防护（PoisoningCheckResult）
│   ├── dedup_service.py     去重（MemoryDedupService）
│   ├── quality_service.py   质量评分（MemoryQualityService）
│   ├── distiller.py         蒸馏（MemoryDistiller，情景→语义）
│   ├── critic.py            批判（MemoryCritic）
│   └── audit_service.py     审计（MemoryAuditService）
│
├── 工具（Agent 可调用，受权限约束）tools.py
│   ├── MemorySearchTool
│   ├── MemoryUpdateTool
│   ├── MemoryTimeTravelTool
│   └── MemoryDiffTool
│
└── 横切
    ├── checkpoint_service.py  WorkingMemoryCheckpointService（检查点）
    └── maintenance.py         过期清理 / 索引维护
```

生命周期：`pre_run_boost(query)` 检索注入 + 投毒过滤 → Agent 运行推理/工具 → `post_run_consolidation()` 蒸馏回写各层记忆。完整角色策略矩阵、HybridRetriever 检索流程、写入约束提示词与工作记忆检查点见 [docs/MEMORY.md](docs/MEMORY.md)。

---

## 五、知识库 / RAG — ParadeDB 多策略检索管道

> 完整设计见 [docs/KNOWLEDGE.md](docs/KNOWLEDGE.md)。

知识库功能基于 **ParadeDB pg18** 统一底座（内置 pgvector 向量索引 + pg_search BM25 索引），支持 `vector` / `BM25` / `hybrid` / `hybrid_rerank` / `graph` 多种检索策略，由 `RetrievalEngine` 按阶段调度并熔断（dense / sparse / graph / trgm 独立熔断）。完整摄取流水线覆盖：多模态解析（pdf/docx/excel/csv/image/audio/video 等）→ 分块（recursive / parent_child / semantic / ragflow_semantic）→ 嵌入 → 去重 → 版本管理 → 图谱抽取 → 定时清理。

```
知识库 / RAG
│
├── 摄取管道（Ingestion）
│   ├── sources/  数据源
│   │   ├── base.py · registry.py
│   │   ├── url_source.py      URL 抓取
│   │   ├── connectors.py      外部连接器
│   │   └── mindmap.py         脑图
│   ├── ingest.py  FileIngestor（扩展名→内容类型分发 + token 估算）
│   ├── ingest_queue.py        异步摄取队列
│   ├── parsers/  解析器（ParserRegistry）
│   │   ├── pdf · docx · excel · csv · json · html · plain
│   │   └── image（视觉/OCR）· audio（ASR）· video（抽帧+语音）
│   ├── chunking/  分块器（registry 工厂）
│   │   └── recursive · parent_child · semantic · ragflow_semantic · separator
│   ├── dedup.py                content_hash 去重
│   ├── compression.py          内容压缩
│   └── graph/extractor_llm.py  LLM 图谱抽取
│
├── 存储底座
│   ├── ParadeDB pg18（统一）
│   │   ├── pgvector  向量索引（默认后端）
│   │   ├── pg_search BM25 索引（paradedb.score）
│   │   └── tsvector GIN + pg_trgm  降级路径
│   ├── vector/  多后端向量工厂（factory.py）
│   │   ├── pgvector_store.py  [默认]
│   │   ├── milvus_store.py
│   │   └── qdrant_store.py
│   └── graph/  图谱存储
│       ├── neo4j_repository.py
│       └── pg_repository.py
│
├── 检索管道（Retrieval）retrieval/
│   ├── engine.py  RetrievalEngine（策略调度 + 熔断编排）
│   ├── dense_retriever.py    multi_backend_dense_retrieve（向量）
│   ├── sparse_retriever.py   BM25（pg_search → tsvector 降级）
│   ├── trgm_retriever.py     pg_trgm 模糊
│   ├── graph/retriever.py    图谱检索
│   ├── rrf_fusion.py         RRF 倒数秩融合（rrf_k=60）
│   ├── circuit_breaker.py    按阶段熔断（dense/sparse/graph/trgm）
│   ├── query_expansion.py    查询扩展
│   ├── query_router.py       策略/知识库路由
│   ├── contextual_rag.py     上下文 RAG
│   ├── crag.py               Corrective RAG
│   └── context_compaction.py 上下文压缩
│   ── 重排：temporal_authority_rerank（时序 + 权威）
│
├── 服务层 services/
│   ├── kb_service.py     知识库 CRUD / 配置
│   ├── chunk_service.py  块管理
│   └── file_service.py   文件管理
│
├── 评测 evaluations/
│   ├── deterministic.py  无 LLM 指标（召回/MRR）
│   ├── llm_judge.py      LLM 相关性评判
│   ├── benchmark.py      基准套件
│   └── service.py
│
├── 维护
│   ├── janitor.py        过期摄取清理
│   ├── maintenance.py    索引维护
│   └── reindex.py        重建索引
│
└── 横切
    ├── cache.py          检索结果缓存（metrics: cache_hit_ratio）
    ├── metrics.py        Prometheus 指标
    └── prompt_templates.py  RAG prompt 模板
```

权限与多租户隔离经 `PermissionPort` 统一判定（KB 资源纳入 ReBAC 关系图），数据层叠加 RLS。完整检索策略对比、BM25 实现、按阶段熔断、评测指标与关键配置见 [docs/KNOWLEDGE.md](docs/KNOWLEDGE.md)。

---

## 六、性能基准与规模实证（D5）

`engine/tests/unit/test_performance_benchmarks.py::TestDagScaleBenchmark` 对双态编排的**拓扑 wave 调度**（`dag_plan.topological_sort`）与**编译期校验**（`planning.preflight.preflight_dag_validate`）做 100 / 300 / 500 节点分层 DAG 基准，纯确定性、零 LLM、零外部依赖，可复现（`-s` 查看 `[scale]` 输出）：

| 节点数 | wave 数 | 最大 wave 宽度 | 拓扑调度 avg | 单节点均摊 | 编译期校验 avg |
|-------|--------|--------------|-------------|-----------|--------------|
| 100 | 10 | 10 | 0.051 ms | 0.51 µs | 0.66 ms¹ |
| 300 | 18 | 17 | 0.198 ms | 0.66 µs | 0.66 ms |
| 500 | 23 | 22 | 0.405 ms | 0.81 µs | 1.09 ms |

¹ 100 节点编译期校验首测 21.68 ms 为配置冷加载缓存所致，稳态（300 / 500 节点）均 < 1.1 ms。

**衰减曲线**：节点数 100→500（5×），拓扑调度延迟仅 0.051→0.405 ms（**7.53×**），呈近线性增长（断言 `< 10×`，排除二次方衰减）；单节点均摊 0.51→0.81 µs，最大并行 wave 宽度达 22。

> 注：本基准覆盖**调度 + 编译期校验**路径，全链路 500 节点 / 24h 长稳执行属 e2e 压测范畴，需在部署环境另行验证。

---

## 七、输入输出结构化契约

重构后所有跨边界数据均通过强类型模型（Pydantic BaseModel / dataclass）传递，替代松散 `dict[str, Any]`。

```
输入输出结构化契约
│
├── 输入负载（domain/entities/run_input.py · Pydantic BaseModel）
│   └── RunInputPayload
│         ├── message: str                 用户原始消息
│         ├── agent_context: dict          Agent 上下文（角色/能力）
│         ├── content_blocks: list[dict]   多模态内容块（dict 形式）
│         └── multimodal_summary: str      多模态摘要（供 LLM 快速理解）
│         ── 便捷属性：query / plan_type；方法：from_dict / to_dict
│
├── 多模态内容块（domain/entities/content_block.py · dataclass）
│   └── ContentBlock
│         ├── type: str                    text / image / audio / video / file
│         ├── storage_url: str | None      对象存储 URL
│         ├── mime: str | None             MIME 类型
│         ├── text: str | None             文本内容
│         └── metadata: dict | None        元数据
│         ── 工厂：from_text / image
│
├── 强类型规划模型（planning/models.py · Pydantic BaseModel，内置校验）
│   ├── TaskSpec   task_id / description / agent_slug / depends_on / can_parallel
│   │              / expected_output / tool / tool_args
│   └── TaskPlan   tasks（1-20 个）/ synthesis_task_id / reasoning（<300 字）
│         ── 校验器：unique_task_ids / depends_on_refs_exist / no_cyclic_dependency
│
└── Run 实体集成（domain/entities/run.py）
      ├── input_payload  存原始 dict，Run.parsed_input 解析为 RunInputPayload
      └── 输出：output_preview / execution_history / manifest（含 content_blocks 结构化输出）
```

`Run` 实体的 `input_payload` 字段存储原始 dict，通过 `Run.parsed_input` 属性解析为 `RunInputPayload`，兼顾存储灵活性与类型安全。

---

## 八、Swarm — 双态编排的动态自主态执行组件

SwarmAgent 是**双态编排的动态自主态执行组件**（tier3：当 tier2 固定模板不适用时，由 `build_plan_tiered` dispatch 委托执行），不再作为独立编排架构存在；外层 Workflow-Led 外壳（security_gate / approval / quality_gate / closure）对其统一收口。核心设计是"配置即路由"：路由决策完全由 PostgreSQL 中的配置表驱动。

```
Swarm（动态自主态执行组件）
│
├── 启用与灰度（AGENTPORTCORE_SWARM_MODE / AGENTPORTCORE_SWARM_GRAY_ENABLED）
│   ├── on       100% 请求走 SwarmAgent（默认，双态编排主路径）
│   ├── canary   按 thread_id hash % 100 < canary_percent 分流（需 GRAY_ENABLED=true）
│   ├── shadow   主路径 + 后台异步双轨 diff（需 GRAY_ENABLED=true）
│   ├── off      禁用 Swarm
│   └── 灰度总开关 GRAY_ENABLED 默认 false：canary/shadow 不生效，统一走 on 主路径
│
├── 配置驱动三张核心表（PG）
│   ├── tool_acl            Agent 工具权限裁剪（block_tools / allow_tools）
│   ├── parallel_groups      Agent 并行分组 + tool_acl 裁剪
│   └── agent_prompts        每个 Agent 的动态 prompt 模板
│
├── 四种路由场景（按复杂度）
│   ├── L1  简单对话    create_react_agent 单 Agent
│   ├── L2  串行子任务  Command(goto=..., graph=PARENT) + create_handoff_tool
│   ├── L3  并行 fan-out  Send() 动态 fan-out + tool_acl 按 group 裁剪
│   └── L4  深度编排    DeepAgentsOrchestrator 适配器 + deep_agent（complexity ≥ deep）
│
├── 热重载管道（PG LISTEN/NOTIFY）
│   PUT /v1/parallel-groups/{id} → db 写入 → NOTIFY swarm_config_changed
│   → 所有 worker config_hotloader 监听 → 30s TTL 缓存失效 → 下次 run 生效（无重启）
│
└── 状态查询 API（/v1/swarm）
      status / agents / federation / canary / checkpoints — 供前端 SwarmMonitor 面板
```

### 启用方式

```bash
export AGENTPORTCORE_SWARM_MODE=on   # on（默认）/ canary / shadow / off
export AGENTPORTCORE_SWARM_GRAY_ENABLED=false  # 默认 false：关闭 canary/shadow 灰度，统一走双态编排主路径
# 启动后所有 /v1/runs/create 请求自动路由到 SwarmAgent
```

---

## 九、开放协议生态（Layer 3 protocol/）

AgentPortCore 遵循 Linux Foundation **AAIF**（Agent AI Foundation）治理框架，以三层协议模型对外暴露能力。**所有协议默认启用**，通过 `.env` 开关控制。

```
开放协议生态（AAIF 治理）
│
├── AG-UI   Agent ↔ User    人机交互事件流（SSE）
│     protocol/ag_ui.py — 12 种内部事件 → AG-UI 标准事件映射
│     agui_event_bus Singleton 统一归一化 → SSE 推前端（AGUI_ENABLED 默认 true）
│
├── A2A     Agent ↔ Agent   多 Agent 协调 Task 协议
│     protocol/a2a.py — A2ATaskStatus 6 态生命周期（submitted→working→input-required→completed/failed/canceled）
│     内部 Agent 自动注册为 A2AAgentSkill（build_internal_agent_cards 批量构建）
│     a2a_trace.py 注入 trace context 跨节点传播（A2A_ENABLED 默认 true）
│
├── MCP     Agent ↔ Tool    工具/数据/提示暴露（3 种传输）
│     protocol/mcp_server.py · protocol/mcp_stdio.py · interfaces/mcp_client.py
│     传输：Streamable HTTP（默认，支持 LB）· SSE · stdio（本地嵌入式）
│     内置多模态工具：ocr / vision_analyze / table_extract / generate_image / transcribe
│     外置服务：mcp_ecosystem/ 独立多模态 MCP Server（MCP_ENABLED 默认 true）
│
├── Skills  技能市场
│     SkillRepositoryPort — 注册 / 发现 / 版本管理 / 执行授权
│     application/use_cases/skill_market.py — 检索 + 能力匹配 + 执行编排
│     持久化：PostgreSQL skill_repository_adapter.py（SKILL_MARKET_ENABLED 默认 true）
│     Git 单一事实源：engine/.../agents/skills/**/skill.yaml，server/startup init_skills 启动扫描注册
│     在线复用：eval/scripts/sync.py 单向同步 skill 到 Langfuse Skills（内容 hash 不变则跳过）
│
└── 协议对齐
      protocol/protocol_aligner.py — 三层协议事件/消息统一对齐
      server/startup/ 启动时 init_protocol_stack 初始化协议栈
```

| 协议 | 版本 | 用途 | 配置开关 |
|------|------|------|---------|
| MCP | v1.30+ | Tool/Resource/Prompt 暴露 | `MCP_ENABLED=true` / `MCP_SERVER_TRANSPORT=streamable_http` |
| A2A | latest | Agent 间任务协作 | `A2A_ENABLED=true` / `A2A_TRACE_CONTEXT_ENABLED=true` |
| AG-UI | draft | 前端 UI 事件流 | `AGUI_ENABLED=true` |
| AAIF | - | 治理框架 | — |

---

## 十、可观测性与追踪体系 (observability/)

> 完整设计见 [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md)（全链路追踪 + 指标 + SLO + 告警 + A2A 传播）。本节为精简总览。

AgentPortCore 以 **OpenTelemetry（OTel）+ Prometheus + Langfuse** 构建运行时可观测基础设施，是 trace / metrics 的**生产者**；评测体系的 `auditability` / `latency` / `token_cost` 三维度在线消费其数据（见第十一节）。核心目标：**全链路可定位 + 默认零外部依赖不影响主流程**。

```
可观测性与追踪体系 (observability/)
│
├── 全链路追踪（OTel）  otel_tracer.py（709 行）
│   ├── trace_id 统一为 run_id_to_trace_id_hex(run_id)（32-hex），run_id 仅作业务标识
│   ├── /trace-view/{id} 一键生成 Tempo / Langfuse / 审计控制台三系统 deep link
│   ├── Phase28 六层 Span 契约（run/supervisor/wave/node/replanner/reflection）
│   └── A2A 跨节点 W3C traceparent 传播（A2A_TRACE_CONTEXT_ENABLED 默认 true）
│
├── 指标体系（统一来源）
│   ├── MetricsCollector：counters/gauges/histograms + run 级 + Token/Latency，渲染为 agentportcore_*
│   └── Prometheus（/v1/metrics/prometheus）：render_all 导出 agentportcore_* + SLO + 官方 python_* 运行时
│
├── SLO 与告警  slo_tracker.py（9 项 SLO）+ alert_service + metrics_alert
│   └── 同一 SLO 连续 3 次违约触发配置自动回滚（对接 config canary）
│
├── 数据平面  Langfuse v4 self-hosted（追踪镜像 LLM span + 评测镜像 score，run_id 关联）
│
├── 内存有界  trace 2000 / run 指标 2000 / histogram 1000 / SLO 违约 2000，按插入顺序淘汰最旧
│
├── 降级策略  OTel / Langfuse / LLM 任一不可达 best-effort 静默降级，默认零依赖全绿
│
└── 部署  docker-compose：otel-collector → tempo · prometheus → grafana · langfuse
      配置文件见 deploy/observability/
```

**Langfuse 数据自动初始化**：`make compose-up` 在服务就绪后自动执行 `scripts/bootstrap-langfuse.sh`，幂等填充 Langfuse v4 UI 全栏目——创建 project API key（写回 `.env`，key 变化时自动重启 api/worker/collector）、修复 ClickHouse `default.traces` 视图（避免 Scores 栏目 500）、同步 Prompts / Evaluators / Skills / Datasets / Annotation Queues，并跑一条**无 LLM 依赖**的 L1 规则测量生成首个 Experiment run。Tracing / Sessions / Users / Models 栏目随真实业务流量自动填充（`enter_langfuse_run_trace` 已标注 `user_id` / `session_id`，业务 LLM span 已带 `provided_model_name` / input / output）。手动重跑用 `make eval-bootstrap-langfuse`；设 `SKIP_LANGFUSE_BOOTSTRAP=1` 可跳过自动初始化。

### 关键端点

| 端点 | 用途 |
|------|------|
| `GET /trace-view/{trace_id}` | 生成 Tempo / Langfuse / 审计控制台三系统跳转链接 |
| `GET /metrics` · `/metrics/prometheus` | 自研指标 JSON 快照 / Prometheus 文本导出 |
| `GET /otel/traces` · `/otel/step-spans` | trace 列表 / 单 trace span 详情 / step 级 span |
| `GET /slo` · `/slo/breaches` · `POST /slo/evaluate` | SLO 合规状态 / 违约历史 / 触发评估 |

---

## 十一、评测集体系 (eval/)

> 完整设计见 [notes/eval/20261209-7-eval.md](notes/eval/v1/20261209-7-eval.md)（四层防护评测体系 + 追踪-评测一体化）。本节为精简总览。

AgentPortCore 采用 **四层防护评测体系**（本地 L1 确定性硬门禁 → Langfuse v4 Experiment 统一测量 → 本地脚本阈值决策 → 降级与逃生），与 `agentportcore.evaluation.EvalLevel` 对齐，全部样本共用统一 JSONL Schema。`eval/scripts/run_experiment.py` 是统一入口：离线先算 L1 硬门禁，再以 `data=` 直传本地 jsonl 到 v4 复算落库，最后读 `eval/gate_config.yaml` 阈值做 exit code 拦截。核心目标：**默认模式（零外部依赖、零 LLM、零平台密钥）下 L1 全绿可复现（方差=0）**，作为 PR 合并的质量门禁。

```
评测集体系 (eval/)
│
├── 四层防护（聚合权重 L1×0.40 + L2×0.35 + L3×0.25；阈值见 eval/gate_config.yaml）
│   ├── L1  确定性硬门禁   黄金轨迹差分 / 测试存在性 / 协议契约（零 LLM，≤60s，零失败才通过）
│   ├── L2  LLM-Judge 评测 v4 复算落库 + 本地取分（阈值 0.8）
│   ├── L3  人工评审评测集 Golden 预置期望分（κ≥0.7）+ 故障注入判定（阈值 0.9）
│   └── ── 测量（平台算分落库）与决策（本地阈值拦截）解耦；加权总分 total≥0.75 双重判定
│
├── 项目评估指标（十二大维度，12 维，数据 SSoT：eval/project_metrics.yaml；算法：eval/project_metrics.py）
│     complex_problem / dynamic_replan / collaboration / security / scale / token_cost
│     extensibility / production_readiness / simplicity / official_stack
│     user_satisfaction / business_value
│     ── 仅用于样本 dimension:<slug> 标签标注与覆盖度统计，不参与能力评分（无权重）
│     ── 要求：每维度 ≥5 条，覆盖率 ≥ 0.95
│
├── 17 维官方框架评测（Phase 2，agentportcore.evaluation 包，数据 SSoT：data/dimensions.yaml；EVAL_USE_LLM=1 时增量产出）
│     Langfuse LLM-as-a-Judge（task_completion/tool_calling/orchestration_correctness/
│       multi_agent_collaboration/instruction_following/memory_consistency/dynamic_replan）
│     治理规则专项（privacy/fairness）· PyRIT（safety，A-D 严重度）· Ragas（rag_quality）
│     opa-py-wasm（tenant_isolation/access_control）· OTel/混沌/locust 薄适配（auditability/reliability/latency/token_cost）
│
├── 生产闭环（Langfuse v4 self-hosted，best-effort）
│   ├── HITL 人工标注  低分样本（<0.6）推入 annotation queue，UI 可评审
│   └── 漂移检测      近 24h vs 前 24h z-score 判定（|z|≥2.0，双边≥5）
│
├── 版本回归守门（Phase 3）
│     eval/scripts/regression_gate.py — 候选 vs 基线快照，默认参考，--block 接 CI
│     runner 全量运行自动存档 snapshots/report-<时间戳>.json
│
├── 双态编排增量覆盖（不重建评测体系，仅增量）
│   ├── tier_degrade 故障（fault-029~032）  四级阶梯降级链断裂
│   ├── oscillation 故障（fault-033~035）   重规划震荡检测与抑制
│   └── dualstate-* 生产回放（7 条 L2）     缓存复用/模板判定/Swarm 切换/并行 wave
│
├── 数据生成与维护（eval/scripts/，全部幂等可重入）
│     gen_golden_traces / convert_tests_to_eval / gen_protocol_contracts
│     extract_production_samples / extract_memory_corpus / gen_l2_samples / adversarial_augment
│     gen_l3_samples / increment_l2（每周 ≥50，幂等）/ drift_monitor / verify_dataset / regression_gate
│     sync.py — judge/agent prompt + skill + code evaluator 单向同步到 Langfuse（Git 唯一权威源，
│                 hash 幂等）；agent prompt 单一事实源为 engine/.../agents/prompt_registry.py，
│                 本地 evaluator 源在 eval/executor/*_evaluator_source.py，与离线门禁复用同一
│                 核心函数；sync.py diff 漂移校验已接 CI（见下）
│
├── 终态验收（make eval-check，CI 门禁）
│     数量下限（L1≥90·L2≥400·L3≥58）/ 维度覆盖≥0.95 / L1 复现方差=0 / L1≤60s
│     默认全绿（pass 且 score≥0.7）/ L2 真实占比≥0.60 / L3 κ≥0.7
│
└── CI 门禁（.github/workflows/eval.yml + ci.yml）
      eval-l1-gate（PR 必过，零平台密钥）/ eval-l2-nightly（非阻塞）/ eval-full（周日全量+归档）
      ci.yml langfuse-regression-gate：四层门禁 + sync.py diff 哈希漂移校验（prompt/skill/evaluator 与平台不一致即阻断）
```

### 当前样本规模

数据集样本规模（当前值，随数据集维护漂移）：**L1 2274 / L2 715 / L3 65**（L1 中 2214 条由 `convert_tests_to_eval.py` 从测试树静态扫描生成，删除/重命名测试后需重跑同步），维度覆盖率 `coverage_ratio=1.0`。

`eval/reports/latest-gate.json` 当前快照（仅 L1 硬门禁，零外部依赖）：`decision=PASS`，L1 `total=2274 evaluated=2274 fail_count=0 avg=1.0`，复现方差=0。平台不可用（鉴权失败/网络抖动/服务宕机）或实验执行超时（`gate_config.langfuse.timeout_seconds`，默认 120s，daemon 线程守护、超时即放弃不拖住 CI）时默认 fail-closed 阻断，显式 `--allow-platform-degraded` 逃生并留审计日志（`eval/reports/degrade-audit.log`），L1 硬门禁永远生效不可绕过。失败明细（含 avg 阈值击穿时拉低均值的最低分样本 drill-down 与统一追踪入口 `/trace-view/{trace_id}`）输出到 CI 日志与报告 `failures` 字段；得分以报告实际内容为准，详见 [notes/eval/20261209-7-eval.md](notes/eval/v1/20261209-7-eval.md)。

### Makefile 命令

```bash
make eval-l1          # L1 确定性评测（PR 必过关卡，<=60s）
make eval-l2          # L2 LLM-Judge（默认兜底；EVAL_USE_LLM=1 启用真实 Judge）
make eval-l3          # L3 人工评审（Golden 预置分 + 故障注入判定）
make eval-all         # 三层全量评测，输出聚合报告（默认零外部依赖全绿）
make eval-check       # 终态验收校验（数量/覆盖/复现/全绿/真实占比/一致性）
make eval-increment   # L2 每周增量样本生成（幂等可重入）
make eval-regression  # 版本回归对比守门（最新快照 vs latest，仅参考；--block 需直接调脚本）
make eval-capacity    # locust 容量压测门禁（SUT 不可达优雅跳过）

EVAL_USE_LLM=1 make eval-l2          # 启用真实 LLM Judge
EVAL_USE_HARNESS=1 make eval-l1       # 对接 PlanBenchmarkHarness
```

---

## 快速启动

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync --all-extras
cd frontend && pnpm install && cd ..
docker compose up -d

# 架构铁律检查
uv run python -m agentportcore.engine.architecture_boundary_checker .

# 全量测试
uv run pytest tests/ -q
```

## 服务启动方式

项目可独立启动的服务如下（authz-service 为可选独立授权服务，默认不启用）：

| 服务 | 模块路径 | 端口 | 说明 |
|------|---------|------|------|
| Engine API | `agentportcore.engine.server.main:app` | 5050 | 主 API 网关（内嵌 Worker 能力，单进程可覆盖后端全部） |
| Engine Worker | `agentportcore.engine.worker.main:app` | 5051 | 独立后台 Worker（分布式部署时单独启动） |
| Product A | `agentportcore.apps.product_a.server.main:app` | 5060 | Layer4 产品 BFF |
| Frontend Gateway | `pnpm dev:gateway` | 5180 | 前端 Vite dev gateway |
| authz-service | `python -m authz_service.main` | 5052 | 独立授权服务（SpiceDB + OPA；仅 `permission_adapter_impl=authz_service` 时需要，默认 postgres 模式不启动） |

### 方式 1：直接运行 main.py（推荐开发时最方便）

```bash
cd engine/src
python -m agentportcore.engine.server.main      # Engine API :5050
python -m agentportcore.engine.worker.main     # Engine Worker :5051

cd apps/product_a/src
python -m agentportcore.apps.product_a.server.main   # Product A :5060
```

入口文件内用 `Path(__file__).resolve().parent.parent` 推导包根目录作为 `reload_dirs`，监控整个包的 `.py` 文件变动触发热重载。

### 方式 2：uvicorn CLI

```bash
# Engine API
uv run uvicorn agentportcore.engine.server.main:app \
  --host 0.0.0.0 --port 5050 --reload \
  --reload-dir engine/src/agentportcore/engine

# Engine Worker
uv run uvicorn agentportcore.engine.worker.main:app \
  --host 0.0.0.0 --port 5051 --reload \
  --reload-dir engine/src/agentportcore/engine
```

### 方式 3：Makefile 命令

```bash
make dev             # 一键全栈：api + worker + product-a + frontend-gateway
make backend-all     # 仅后端 3 个进程
make api             # 只起 Engine API
make worker          # 只起 Engine Worker
make product-a       # 只起 Product A
make frontend        # 只起 Frontend Gateway
make dc-up           # Docker Compose 全栈（裸命令，不构建）
make compose-up      # Docker Compose 一键部署全栈（推荐：自动构建 slim + 健康检查 + 兜底拉起 + Langfuse 全栏目数据自动初始化）
make compose-down    # Docker Compose 停止并移除容器（保留数据卷）
make k8s-up          # K8s 一键部署核心引擎 + 可观测性（kubeadm / kind / docker-desktop 自适应）
make k8s-up-ui       # K8s 一键部署（额外部署 product-a + frontend）
make k8s-down        # K8s 删除整个 namespace
make test            # 全量 pytest
make lint            # ruff 检查
make eval-bootstrap-langfuse  # 手动重跑 Langfuse 全栏目数据初始化（幂等；SKIP_LANGFUSE_BOOTSTRAP=1 可跳过 compose-up 内的自动调用）
```

### 本地调试覆盖（`.env.local`，双模式零侵入切换）

项目支持「Docker Compose 一键部署」与「PyCharm / uvicorn 本地调试」共用同一套基础设施（pg / redis / minio / otel / prometheus / grafana / langfuse 等）。仓库根目录的 `.env.local`（已被 `.gitignore` 忽略，不会进入镜像）会在 `.env` 之后以覆盖方式加载：

- 加载优先级：**真实 shell 环境变量 > `.env.local` > `.env` > 字段默认值**。
- **授权默认走 `authz_service`**（与容器内 `.env` 一致），本地调试无需在 `.env.local` 覆盖 `permission_adapter_impl`。
- **运行时兜底**：当 `authz-service` 不可用（连接失败 / 超时）时，非 prod 环境会自动降级到 `postgres` 适配器兜底鉴权（PG 也失败才 fail-open 放行），prod 强制 fail-close 拒绝。降级告警与影子不一致告警均做 60s 节流，避免刷屏。
- **误 deny 兜底（可选，仅非 prod）**：本地 `authz-service` 刚启动、数据未同步全导致误 deny 时，可在 `.env.local` 设 `AGENTPORTCORE_DEV_AUTHZ_DENY_PG_RECHECK=true`，此时 authz 返回 deny 但 PG 返回 allow 会以 PG 为准放行且不记 deny 审计；prod 下 authz 必须权威，开启此开关将拒绝启动。
- `.env.local` 仅用于本地其他个性化覆盖；容器内不含该文件，仍以 `.env` 为准，双模式互不干扰。

加载逻辑见 `engine/src/agentportcore/engine/config/settings.py`，降级逻辑见 `engine/src/agentportcore/engine/infrastructure/authz/authz_service_adapter.py`。

## Engine API 端点概览（:5050）

FastAPI 路由全部挂载在 `/v1` 前缀下，Swagger UI: `http://localhost:5050/docs`。

| Router | 路径前缀 | 核心端点 | 说明 |
|--------|---------|---------|------|
| **auth** | `/v1/auth` | 登录 / 注册 / 验证码 / JWT 刷新 / MFA / SSO / Passkey | 用户认证（argon2 + JWT + TOTP MFA + OIDC SSO + WebAuthn Passkey） |
| **core** | `/v1/agents` `/v1/runs` `/v1/threads` | 注册表、Run CRUD、Thread、消息 | Agent 注册 → 调度执行 → 会话消息全链路 |
| **orchestrator** | `/v1/orchestrator` | `POST /run` · `GET /info` · `POST /assess-complexity` | 双态编排 L1-L4 入口（SSE 流） |
| **iam** | `/v1/iam` | 权限授予/撤销/查询 · 组管理 · ABAC 热管理 | 独立权限管理面（见 PERMISSION.md） |
| **agent_config** | `/v1/agent-configs` | CRUD + `list-visible` (ACL) + `resolve-context` + `set-default` | Agent 配置实例级管理，ShareScope 四种可见性 |
| **tools** | `/v1/tools` `/v1/toolboxes` `/v1/graph` | 工具注册、Toolbox 版本管理、知识图谱 | 工具与图谱 |
| **knowledge** | `/v1/kbs` `/v1/search` | KB CRUD、文件上传、chunk 操作、向量搜索、图谱 | ParadeDB + pgvector 持久化（见 KNOWLEDGE.md） |
| **multimodal** | `/v1/multimodal` | OCR / Vision / Image Gen / Transcribe | 多模态能力 |
| **flows** | `/v1/flows` `/v1/collaborations` `/v1/checkpoints` | Flow CRUD + 运行、Collaboration 状态机、Checkpoint | LangGraph DAG 执行、多 Agent 平级协作、线程持久化 |
| **platform** | `/v1/scheduler` `/v1/admin` `/v1/security` `/v1/governance` | 调度器 stats、管理员快照、四层安全门控、治理评估 | 运维/安全视角 |
| **observability** | `/v1/otel` `/v1/metrics` `/v1/blackboard` `/v1/hitl` | Trace/Span 查询、Prometheus 导出、Blackboard 快照、人工审批 | OpenTelemetry + HITL 护栏 |
| **advanced** | `/v1/market` `/v1/evaluations` `/v1/federation` | 市场匹配、评估运行、联邦节点注册/远程调用 | Agent 市场、离线评估、跨引擎联邦 |
| **supervisor** | `/v1/supervisor` | 监督器状态 / 干预 | 运行时监督与干预 |
| **swarm_status** | `/v1/swarm` | status / agents / federation / canary / checkpoints | Swarm 运行时状态查询 |
| **protocol** | `/mcp` `/a2a` | MCP 协议入口 (Streamable HTTP) + A2A Task 协议 | 开放协议生态 |
| **dag_canvas** | `/v1/dag-canvas` | DAG 画布操作（需开关启用） | 前端可视化 DAG 编排 |
| **a2a_tasks** | `/a2a` | A2A Task API（需 `enable_a2a_protocol_v1` 启用） | A2A 任务协议 |

**ShareScope 四种可见性**: `private` (仅 owner), `group` (共享给指定组, 数据源自 `group_members`, 由 SCIM 同步或管理台 `/v1/iam/groups` CRUD 写入, 适配器内部展开祖先链递归继承), `tenant` (同租户所有用户), `public` (跨租户所有用户可见); 可见性统一经 PermissionPort 判定, 不再直连资源表。ABAC 约束 (OPA rego 策略 / 运行模式 / 主体风险画像 / 资源密级) 可经 `/v1/iam/abac/*` 接口与管理台「ABAC 约束管理」Tab 运行时热管理，无需重启。

## 开发约定

1. **构造注入**：禁止 Service Locator 反模式，Port 依赖通过 `CoreFacade` / `DynamicPortBundle` 单例工厂构造注入
2. **Schema 物理隔离**：引擎表 `agentportcore`，产品表 `product_a`
3. **API 与 Worker 分离**：Control Plane (FastAPI) + Data Plane (Worker) 进程分离，PG 协调
4. **契约先行**：新 Port 实现必须通过 `tests/contracts/test_core_port_protocol.py` 双向契约测试
5. **Mock 优先**：单元测试用 `domain.mocks` Fake Port 隔离，不依赖 LangGraph / eval_engine
6. **架构铁律**：任何 `architecture_boundary_checker` 失败都是**构建阻塞级**错误
7. **覆盖率基线**：`make cov` 生成 `engine/coverage.xml`（排除 tests / alembic / domain.mocks）；当前 engine 套件对 `agentportcore` 包行+分支覆盖约 **39%**，coverage.xml 行率约 **44%**。HTTP router 层主覆盖源为 `engine/tests/integration/test_routers_db.py`：基于真实 Postgres 用 TestClient 端到端覆盖 200/401/404/422/503 五类分支，已将 `dag_canvas` 9.4%→**55.8%**、`swarm_status`→**82%**、`orchestrator`→**81%**、`server/main`→**70%**；无 PG 时该模块自动跳过，不影响零依赖默认全绿。

## 技术栈

| 域 | 选型 |
|---|---|
| 语言 | Python 3.14.6 / TypeScript 5.x |
| 后端框架 | FastAPI + **LangGraph 1.2+** + LangChain 1.3+ + deepagents 0.7+ |
| 前端框架 | Vue 3.x + Vite + pnpm workspace |
| 数据库 | ParadeDB pg18（pgvector + asyncpg + psycopg 双驱动） |
| 授权（可选） | SpiceDB + OPA（authz-service 封装，默认 postgres 模式不启用） |
| ORM / 迁移 | SQLAlchemy 2.0 async + Alembic |
| 包管理 | uv workspace (后端) / pnpm workspace (前端) |
| 可观测性 | OpenTelemetry / Prometheus / Langfuse |
| 协议生态 | **MCP** (Streamable HTTP/SSE/stdio) · **A2A** (Task 协议 + Agent Card) · **AG-UI** (12 种事件流) · **Skills** (技能市场) · 全部经 **AAIF** 治理框架合规 |
| 联邦 | FederationRouter P2P 跨节点远程调用（可选，默认关闭） |
| 质量 | pytest 9 / pytest-asyncio / ruff / basedpyright |

## 文档导航

| 文档 | 内容 | 目标读者 |
|------|------|---------|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 项目架构全景（核心机制 / 协议栈 / 部署 / 技术栈 / I-O 契约 / ExecutionMode） | 所有开发者 |
| [docs/PORT_ADAPTER.md](docs/PORT_ADAPTER.md) | 契约优先的双核心端口-适配器：分层模型 / 双核心 / 端口-适配器 / 十条铁律 | 架构师 / 资深后端 |
| [docs/ORCHESTRATION.md](docs/ORCHESTRATION.md) | 双态编排架构（外层主骨架 + 四级阶梯规划） | 后端 / 架构师 |
| [docs/PERMISSION.md](docs/PERMISSION.md) | RBAC + ReBAC + ABAC 组合权限 + 独立授权服务 + IAM 管理面 | 后端 / 安全 |
| [docs/MEMORY.md](docs/MEMORY.md) | 六层认知记忆架构 + 协调器 + 质量安全流水线 | 后端 |
| [docs/KNOWLEDGE.md](docs/KNOWLEDGE.md) | RAG / 知识库（ParadeDB 多策略检索管道） | 后端 |
| [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md) | 可观测性与追踪体系（OTel / Metrics / SLO / 告警 / A2A 传播） | 后端 / SRE |
| [notes/eval/20261209-7-eval.md](notes/eval/v1/20261209-7-eval.md) | 四层防护评测体系 + 追踪-评测一体化（v4 Experiment 统一测量 + 本地阈值决策 + 降级逃生） | 后端 / QA |
| [docs/ARCHITECTURE_QUICKSTART.md](docs/ARCHITECTURE_QUICKSTART.md) | 三层架构速记图 + 代码示例 + Port 速查表 + 铁律 Checklist | 新开发者 / 快速上手 |
| [docs/deployment.md](docs/deployment.md) | 部署指南（Docker / K8s / 环境变量） | 运维 / DevOps |
| [docs/ADR-001-port-protocol-source.md](docs/ADR-001-port-protocol-source.md) | `contracts/ports.py` 唯一权威 Port 契约源的决策记录 | 架构决策者 / Reviewer |
| [docs/unique-features.md](docs/unique-features.md) | AgentPortCore 独有特性列表 | 产品 / 客户 |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | 版本变更日志 | 全体开发者 |
| [frontend/packages/shared-lib/src/types/ports.ts](frontend/packages/shared-lib/src/types/ports.ts) | Port 协议 TypeScript 类型定义（1:1 映射 contracts） | 前端开发者 |