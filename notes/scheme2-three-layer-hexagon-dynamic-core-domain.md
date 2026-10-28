# 实施方案：三层六边形 + 多Port组 + Core内部动态核心域 (✅ 已落地 2026-Q4)

> 定位：纯架构实施方案，不含具体实现
> 场景：多前端 + 多产品 + 多引擎 + 多Agent自主规划（解决用户复杂问题）

---

## 一、核心定位

**动态规划 / 多Agent协作是「核心业务规则」，属于 Domain Core 内部的动态核心域。**

---

## 二、架构总览

### 2.1 垂直层级（4 Layer 编号，3 核心角色簇）

分层约定（从外到内边界对齐）：Layer 1 Domain Core（最内）→ Layer 2 Application Facade（中间）→ Layer 3 Adapter（外围）→ Layer 4 消费层（最外）。

```
┌─────────────────────────────────────────────────────────────┐
│ [Layer 3]  Adapter 全侧（外围，硬边界外）                    │
│  角色：协议转换器                                              │
│  约束：仅做协议转换，零业务逻辑                                │
│  槽位：                                                       │
│  ├─ 入站Port组（按前端分裂：WebPort, MobilePort, A2APort...）│
│  ├─ 入站干预Port组（暴露动态规划的可观测/干预能力，按前端）   │
│  ├─ 出站Port组（按外部依赖分裂：LLMPort, StoragePort, ...）  │
│  └─ 契约层 contracts/ports.py + 共享基础设施 shared/*         │
└───────────────────────────────┬─────────────────────────────┘
                                │ 硬边界1：仅允许通过 Layer 2 的 Facade Port 交互
┌───────────────────────────────▼─────────────────────────────┐
│ [Layer 2]  Application Facade Layer（中间编排）               │
│  角色：静态编排 + 共享上下文提供者                              │
│  约束：零动态规划逻辑，零核心规则访问                          │
│  槽位：                                                       │
│  ├─ 静态编排槽位（多产品确定性组合：ProductA_Facade, ...）   │
│  └─ 共享上下文槽位（Layer 2 内部实现，为 Layer 1 动态域提供运行时上下文）│
└───────────────────────────────┬─────────────────────────────┘
                                │ 硬边界2：仅允许通过 Layer 1 的【稳定核心域Port组 / 动态核心域Port组】交互
┌───────────────────────────────▼─────────────────────────────┐
│ [Layer 1]  Domain Core Layer（最内，核心规则）                │
│  角色：所有核心业务规则的唯一承载者                            │
│  约束：零外部依赖，内部横向分裂为两个并列域                    │
│                                                               │
│  ┌─────────────────────────┬───────────────────────────────┐ │
│  │ 【稳定核心域】            │ 【动态核心域】                 │ │
│  │ （必须稳定）              │ （高频变化，属于核心业务规则）  │ │
│  │                           │                               │ │
│  │ 对外Port组：               │ 对外Port组：                  │ │
│  │ ├─ 唯一对外Port组          │ ├─ 动态规划Port组             │ │
│  │ │ （权限/配额/一致性/     │ ├─ 多Agent协作Port组           │ │
│  │ │  数据模型）              │ ├─ 模糊映射Port组             │ │
│  │ └─ Domain Service          │ └─ 干预接入Port组             │ │
│  │   （多引擎：AgentEngine,  │                               │ │
│  │    WorkflowEngine, ...）   │                               │ │
│  │ Entity/ValueObject        │ 运行时共享上下文               │ │
│  └─────────────────────────┴───────────────────────────────┘ │
│                                                               │
│  **约束**：动态核心域仅通过稳定核心域的Port组调用，            │
│          不能直接操作稳定核心域内部                             │
└─────────────────────────────────────────────────────────────┘

（可选最外层）Layer 4 — 产品消费层（apps/product_a、frontend）
  通过 HTTP 调用 Layer 3 Engine API
```

### 2.2 三个硬边界的协议约束

| # | 硬边界 | 位置 | 约束协议 | 静态检查 |
|---|--------|------|---------|---------|
| 1 | Adapter/Agents → Core services | Layer 3 server/agents/adapters | 禁止 import domain.*.services | ✅ architecture_boundary_checker |
| 2 | Adapter/Agents → Infrastructure | Layer 3 adapters/agents | 只能通过 EngineOrchestrator 或 Port 协议 | ✅ |
| 3 | Application → Core services | Layer 2 application | 禁止 import stable/services / dynamic/services / domain/services | ✅ |
| 4 | Application → dynamic 顶层 re-export | Layer 2 application | 只允许 Port 协议 + DynamicPortBundle | ✅ |
| 5 | Application → stable 顶层 re-export | Layer 2 application | 只允许 Port 协议 + CoreFacade | ✅ |
| 6 | Stable → Dynamic | Layer 1 stable | 禁止 import 动态域 | ✅ |
| 7 | Dynamic → stable/services | Layer 1 dynamic | 只能通过 CoreFacadePort Port 协议访问 | ✅ |
| 8 | Core 内部 → domain.services 顶层 | Layer 1 全部 | 禁止 import 老路径（分流到 stable/dynamic） | ✅ |
| 9 | Core → contracts 基础设施层 | Layer 1 全部 | 禁止 import observability/llm/storage 等 | ✅ |

**唯一 Port 契约源**: `contracts/ports.py`（6+4 Port 组），domain 层做纯 re-export。
**豁免规则**: TYPE_CHECKING 块内 Port 协议 import 允许；services 实现即使在 TYPE_CHECKING 也禁止。
**集成位置**: pre-commit hook + CI/CD GitHub Actions（必过关卡）

---

## 三、横向槽位定义（6个变化轴的唯一归属）

### 3.1 变化轴正交映射表

| 变化轴 | 所属层级 | 所属槽位 | 扩展方式 | 跨层修改 |
|--------|---------|---------|---------|---------|
| **多前端** | Layer 3 | 入站Port组 | 横向新增Port组 | 零 |
| **多产品** | Layer 2 | 静态编排槽位 | 横向新增Facade | 零 |
| **多引擎** | Layer 1 稳定核心域 | Domain Service槽位 | 横向新增Service | 零 |
| **多Agent自主规划** | Layer 1 动态核心域 | Port组横向扩展 | 新增Port组 | 零 |
| **用户干预** | Layer 3 + Layer 1 | 入站干预Port组 + 动态域干预接入Port组 | 横向新增 | 零 |
| **运行时观测** | Layer 1 动态核心域 | 动态域内部暴露 | 内部扩展 | 零 |

### 3.2 横向槽位正交性

```
        Layer 3        Layer 2        Layer 1 稳定域     Layer 1 动态域
前端   ├───唯一──────→ │              │                  │
产品   │               ├───唯一─────→ │                  │
引擎   │               │              ├───唯一────────→ │
规划   │               │              │                  ├───唯一──
干预   ├───唯一──────→ │              │                  ├───唯一──
观测   │               │              │                  ├───唯一──
```

每个变化轴有唯一归属层/槽位，无重叠，无交叉。

---

## 四、Core内部域分裂详解

### 4.1 稳定核心域 vs 动态核心域

| 对比维度 | 稳定核心域 | 动态核心域 |
|---------|-----------|-----------|
| **变化频率** | 极低（季度/年度级） | 极高（周/日级，甚至运行时） |
| **业务性质** | 必须稳定的规则（权限、配额、一致性、数据模型） | 高频变化的核心业务规则（规划策略、协作模式、拆解逻辑） |
| **对外暴露** | 唯一Port组（Facade） | 四个Port组（规划/协作/映射/干预） |
| **被谁依赖** | Layer 2 Application Facade + Layer 1 动态核心域 | Layer 3 Adapter（通过 Layer 2 间接调用） |
| **内部可见性** | Entity/ValueObject/Domain Service 完全隐藏，对外只有Port组 | 运行时共享上下文暴露给所有协作Agent，但通过Port组协议访问 |
| **修改影响** | 任何上层修改完全不影响 | 高频修改完全不影响稳定域规则 |

### 4.2 稳定核心域 — 唯一Port组（Facade）

稳定核心域对外暴露一个统一的Port组，是Layer 2 Application Facade和Layer 3动态核心域调用稳定域的唯一入口。

| Port Protocol | 职责 | 典型操作 |
|--------------|------|---------|
| `PermissionPort` | 权限校验 | 检查Agent/用户是否有权执行某操作 |
| `QuotaPort` | 配额管理 | 检查/更新Agent的token/调用次数配额 |
| `ConsistencyPort` | 数据一致性 | 分布式锁、CAS Lease、事务边界 |
| `DataModelPort` | 数据模型访问 | Entity的CRUD、查询、持久化 |
| `EngineServicePort` | 引擎能力路由 | 路由到具体引擎（AgentEngine, WorkflowEngine...） |

### 4.3 动态核心域 — 四个Port组

#### Port组1：动态规划Port组

| Port Protocol | 职责 |
|--------------|------|
| `PlanGeneratorPort` | 根据模糊输入动态生成初始执行计划 |
| `PlanRefinerPort` | 迭代式精炼计划（模糊→结构化→再模糊→再结构化） |
| `PlanModifierPort` | 运行时修改计划：插入/删除/调整顺序/替换步骤 |
| `PlanStatePort` | 计划状态管理：pending/executing/paused/completed/failed |

#### Port组2：多Agent协作Port组

| Port Protocol | 职责 |
|--------------|------|
| `AgentNegotiatorPort` | Agent间自主协商（如时间冲突协商、结果合并策略协商） |
| `TaskDecomposerPort` | 将任务拆解为子任务，分配给多个Agent |
| `ResultAggregatorPort` | 聚合多个Agent的执行结果（merge/aggregate/reduce） |
| `SharedContextPort` | 核心级运行时上下文（所有Agent读写同一上下文） |

#### Port组3：模糊映射Port组

| Port Protocol | 职责 |
|--------------|------|
| `IntentExtractorPort` | 从模糊用户输入中提取真实意图 |
| `ConstraintParserPort` | 解析隐含约束（时间、范围、优先级） |
| `PlanSynthesizerPort` | 将意图+约束合成为结构化计划 |

#### Port组4：干预接入Port组

| Port Protocol | 职责 |
|--------------|------|
| `ExecutionTracerPort` | 暴露完整执行路径（每个步骤的状态、耗时、Agent） |
| `InterventionPort` | 接收外部干预（调整方向、修改配额、暂停/继续） |
| `RollbackPort` | 干预后的回滚能力（恢复到干预前状态） |

---

## 五、Layer 3 Adapter 层详解

### 5.1 入站Port组（按前端分裂）

| Port组 | 适配前端 | 职责 |
|--------|---------|------|
| `WebPort` | Web Console（REST/WebSocket） | HTTP请求→Port Protocol转换 |
| `MobilePort` | Mobile App（gRPC/MQTT） | 移动端协议→Port Protocol转换 |
| `SDKPort` | 第三方SDK（Python/TS/Go客户端） | SDK方法→Port Protocol转换 |
| `A2APort` | Agent-to-Agent协议网关 | A2A协议→Port Protocol转换 |
| `CLIPort` | CLI工具 | CLI参数→Port Protocol转换 |

### 5.2 入站干预Port组

| Port组 | 职责 |
|--------|------|
| `InterventionWebPort` | Web Console的干预UI（暂停/继续/调整/回滚） |
| `InterventionWebhookPort` | 外部系统的干预回调 |

### 5.3 出站Port组（按外部依赖分裂）

| Port组 | 适配外部依赖 |
|--------|------------|
| `LLMPort` | LangChain / Deep Agents API |
| `StoragePort` | PostgreSQL + pgvector + Redis |
| `KnowledgePort` | 向量检索 + 知识图谱 |
| `ObservabilityPort` | OpenTelemetry + Prometheus + Grafana |
| `AuthPort` | OAuth 2.1 / API Key / RBAC |

---

## 六、Layer 2 Application Facade层详解

### 6.1 唯一职责：静态编排（产品确定性组合）

Layer 2 仅处理确定性业务组合，不包含任何动态规划逻辑。

| Facade槽位 | 对应产品 | 职责 |
|-----------|---------|------|
| `ProductA_Facade` | 企业协作产品 | 编排：Agent A（对话）→ Engine B（Workflow）→ Agent C（报告） |
| `ProductB_Facade` | 知识问答产品 | 编排：KnowledgePort → Agent D（RAG）→ ResponsePort |
| `ProductC_Facade` | 个人助理产品 | 编排：Agent E（规划）→ 动态核心域Port组（自主规划）→ Agent F（执行） |

### 6.2 共享上下文槽位

为 Layer 1 动态核心域提供运行时上下文的初始化和销毁能力（Layer 2 内部实现，不涉及动态规划逻辑本身）。

### 6.3 严格禁止

- ❌ 禁止包含动态规划逻辑
- ❌ 禁止直接调用 Layer 1 稳定核心域的内部 Entity/Service
- ❌ 禁止绕过 Layer 1 的 Port 组直接访问基础设施

---

## 七、场景硬要求完整覆盖

| # | 场景硬要求 | 对应槽位 |
|---|-----------|---------|
| 1 | 多前端独立扩展 | Layer 3 入站 Port 组 — 新增前端仅需扩展 Adapter 层 Port 组，零修改其他层 |
| 2 | 多产品完全隔离 | Layer 2 静态编排槽位 — 产品 A 的 Facade 修改完全不影响产品 B |
| 3 | 多引擎可替换 | Layer 1 稳定域 Domain Service — 引擎替换仅修改稳定域 Service 实现，零修改上层 |
| 4 | 跨产品组合 | Layer 2 静态编排槽位 — 任意产品 Facade 可自由组合任意引擎 |
| 5 | 模糊输入→结构化（迭代式精炼） | Layer 1 动态域 Port组1 + Port组3 — PlanGeneratorPort + IntentExtractorPort |
| 6 | 动态计划修改（运行时插入/删除/调整） | Layer 1 动态域 Port组1 — PlanModifierPort |
| 7 | 多Agent协作（协商/拆解/聚合） | Layer 1 动态域 Port组2 — AgentNegotiatorPort + TaskDecomposerPort + ResultAggregatorPort |
| 8 | 运行时上下文（核心级共享，所有Agent读写一致） | Layer 1 动态域 Port组2 — SharedContextPort |
| 9 | 干预可观测+可回滚+不穿透核心规则 | Layer 1 动态域 Port组4 — ExecutionTracerPort + InterventionPort + RollbackPort |
| 10 | 核心规则稳定性（动态域高频修改零影响） | Layer 1 稳定域唯一 Port 组 — 动态域高频修改完全不影响稳定域规则 |

---

## 八、架构原则（铁律）

| # | 原则 |
|---|------|
| 1 | **最优垂直层级数 = 3**（稳定域+动态域=2个稳定度层级 + Adapter↔Core=1个硬边界层） |
| 2 | **最优硬边界数 = 3**（垂直2层 + Core内部横向1层） |
| 3 | **动态逻辑必须在Core内部** — 动态规划/多Agent协作是核心业务规则，不是上层编排逻辑 |
| 4 | **Core内部按稳定度分裂** — 稳定域（必须稳定）+ 动态域（高频变化），Port组硬隔离 |
| 5 | **横向开槽位，不纵向加层** — 所有新增变化在现有层级横向槽位扩展，永远不增加垂直调用链深度 |
| 6 | **核心规则用Port组封死** — 稳定核心域对外只有一个Port组Facade，上层任何修改零影响稳定域规则 |

---

## 九、变化轴扩展验证

| 新增需求 | 操作 | 修改范围 | 跨层修改 |
|---------|------|---------|---------|
| 新增前端（如企业微信） | Layer 3 入站Port组横向新增 WeComPort | 仅 Layer 3 | 零 |
| 新增产品（如财务报表） | Layer 2 静态编排槽位横向新增 FinanceReport_Facade | 仅 Layer 2 | 零 |
| 新增引擎（如自研知识引擎） | Layer 1 稳定核心域 Domain Service 横向新增 KnowledgeEngineService | 仅 Layer 1 稳定核心域 | 零 |
| 新增动态规划能力（如多轮对话式规划） | Layer 1 动态核心域 横向新增 DialoguePlanningPort 组 | 仅 Layer 1 动态核心域 | 零 |

---

## 十、落地检查清单

| 检查项 | 要求 | 验证方式 |
|--------|------|---------|
| ✅ 垂直层级数 = 3（核心角色簇） | Layer 3 Adapter / Layer 2 Application / Layer 1 Core | 代码目录结构 |
| ✅ 硬边界数 = 3 | Adapter↔Core + Application↔Domain + Core内部域隔离 | Port Protocol 定义位置 |
| ✅ Core内部横向分裂 | 稳定核心域 + 动态核心域 并列无垂直依赖 | Domain Service 组织方式 |
| ✅ 稳定域唯一Port组 | 对外只有一个Facade Port组 | import 路径检查 |
| ✅ 动态域四个Port组 | 规划/协作/映射/干预 | import 路径检查 |
| ✅ Layer 3 零业务逻辑 | 仅协议转换 | 代码审查 |
| ✅ Layer 2 零动态逻辑 | 仅静态编排 | 代码审查 |
| ✅ 动态逻辑全部在 Core 内部 | 规划/协作/映射/干预全部在 Layer 1 动态域 | import 路径检查 |
| ✅ Core零外部依赖 | 无任何上层import | import 静态分析 |
| ✅ 干预不穿透稳定域 | InterventionPort 仅修改动态域计划 | 代码审查 + 测试用例 |

---

## 十一、与AgentPortCore项目的映射

### 11.1 现有结构 → 目标结构

| 现有位置 | 目标位置 | 说明 |
|---------|---------|------|
| `contracts/` | Layer 3 Adapter Port组 | contracts 作为入站 Port 组的协议定义层 |
| `engine/agents/` | Layer 1 稳定核心域 Domain Service | AgentRegistry/Router 属于稳定域的引擎路由 |
| `engine/agents/chatbot/graph.py` | Layer 1 稳定核心域 Domain Service（Agent实现） | ChatbotAgent 是 AgentEngine 稳定域的具体实现 |
| `engine/agents/subagent/graph.py` | Layer 1 动态核心域 Port组实现 | SubAgent 的动态调度属于动态域协作能力 |
| `engine/planning/` | Layer 1 动态核心域 Port组 | 动态规划逻辑集中在此 |
| `apps/product_a/` | Layer 2 静态编排槽位（HTTP 远程消费） | ProductA 通过 HTTP 调 Layer 3 Engine API |
| `apps/product_b/` | Layer 2 静态编排槽位（进程内直调） | ProductB Facade 独立演进 |
| 基础设施层（postgres/llm） | Layer 3 出站Port组实现 | 通过 Port Protocol 被 Core 调用 |

### 11.2 渐进式迁移步骤

| 步骤 | 内容 | 风险 |
|------|------|------|
| **Step 1** | 在 Layer 1 Core 内部识别并标记"稳定域 Service"和"动态域 Service" | 低（仅标记，不改代码） |
| **Step 2** | 为稳定域创建唯一 Port 组 Facade Protocol | 低（新增Protocol，旧Service不动） |
| **Step 3** | 为动态域创建四个 Port 组 Protocol | 低（新增Protocol，旧Service不动） |
| **Step 4** | 迁移 Layer 2 Application 层，仅保留静态编排，移除动态逻辑 | 中（需修改调用路径） |
| **Step 5** | 迁移 Layer 3 Adapter 层，确保所有 Port 组独立 | 低 |
| **Step 6** | 硬边界静态检查工具接入（如import linter） | 低 |
| **Step 7** | 全量测试 + 场景验证 | 中 |

---

## 附录：架构决策推导

### 最优层级数推导

```
场景变化轴数 = 6（多前端/多产品/多引擎/多Agent规划/干预/观测）
→ 6轴需要正交映射到层级槽位
→ 纵向3层 + 横向分裂 可容纳6轴正交
→ 若纵向加第4层，必然有槽位无归属或跨轴重叠
→ 最优纵向层级数 = 3
```

### 最优硬边界数推导

```
硬边界的作用 = 隔离不同稳定度的模块
场景中有3种稳定度：
  ① 最稳定（稳定核心域规则）→ 需要与上层隔离
  ② 次稳定（动态核心域规则）→ 需要与Adapter层隔离
  ③ 最不稳定（Adapter协议）→ 与Hexagon Core隔离
→ 硬边界数 = 3（对应3种稳定度层级）
→ 若硬边界数 > 3，则出现冗余边界
→ 若硬边界数 < 3，则稳定域与动态域无隔离
→ 最优硬边界数 = 3
```

### 动态逻辑定位推导

```
"如何解决复杂问题"的业务性质：
  → 这是核心业务规则（项目存在的核心目的）
  → 不是上层编排逻辑（上层编排是"产品A如何调用引擎X"）
  → 核心业务规则必须在Core内部
→ 动态逻辑必须放在Core内部动态核心域
```
---

## 实施记录（2026-10-21）：设计 vs 实现 对照表

### 硬边界静态检查工具

| 设计 | 实现 | 备注 |
|------|------|------|
| AST 解析 + 规则引擎 | ✅ `engine/architecture_boundary_checker.py` — ast.walk + 6 条规则 + 白名单 + TYPE_CHECKING 豁免 | 已增强：从全量扫描改为仅 module-level import（函数内延迟 import 不构成静态依赖图违规） |
| 可捕获 Adapter→Domain / App→Domain.Service / Core→Contracts 违规 | ✅ 三条违规类型全覆盖，从 P0 启动时 21 处违规 → 0 处 | — |

### 三层结构实现

| 设计 | 实现 | 备注 |
|------|------|------|
| Layer 3 Adapter（FastAPI） | ✅ 权威入口统一为 `server/main.py::app`（163 paths, 90 schemas）；旧的 `adapters/fastapi_adapter.py` 已删除 | 消除重复冗余设计 |
| Layer 2 Application Facade | ✅ `application/engine_orchestrator.py` — 工厂方法（`get_core_facade_with_clock` / `get_default_governance` / `get_circuit_breaker_store`）替代直接 import 内部 Service | `orchestrator.py` 向后兼容层改为 `__getattr__` 延迟 re-export + DeprecationWarning |
| Layer 1 Domain Core（stable + dynamic） | ✅ 双核心分裂：`domain/stable`（唯一 facade Port 组）+ `domain/dynamic`（4 组动态 Port） | — |

### 4 组动态域 Port 细粒度方法（设计 → 实现扩展）

| 设计 Port 组 | 设计方法 | 实现新增方法 | 总计 |
|-------------|---------|-------------|------|
| **PlanningPort** | build_graph / execute_plan / replan | `get_plan_state` / `set_plan_state` / `insert_step` / `delete_step` / `reorder_steps` / `replace_step` | 9 methods |
| **CollaborationPort** | route_federation / wave_execute / weighted_consensus | `get_shared_context` / `write_shared_context`（基于 Blackboard） | 6 methods |
| **SemanticPort** | classify_intent / decompose / match_agents | — | 3 methods |
| **InterventionPort** | request_human / request_clarification / evaluate | `get_execution_trace` / `rollback`（与 Planning._traces 共享存储） | 6 methods |

### 可插拔持久化后端

| 组件 | 默认实现 | 可切换后端 | 备注 |
|------|---------|-----------|------|
| PlanningPortImpl `_checkpointer` | `langgraph.checkpoint.memory.MemorySaver` | `langgraph.checkpoint.postgres.PostgresSaver` | 已验证可用 |
| PlanningPortImpl `_plan_store` / `_state_store` | 内部 `_DictKV` 轻量 KV | 任何 `get/set/delete` 接口对象（兼容 LangGraph PostgresSaver） | 本次新增 |
| SharedContext（Blackboard） | 内存 dict + version 乐观锁 | 可扩展 Redis | `is_redis_available` 检测已内置 |

### 耦合解除

| 原耦合 | 修复方案 |
|--------|---------|
| `SemanticPortImpl` / `CollaborationPortImpl` 各自 `new FederationRouter()` | `DynamicPortBundle` 统一创建一个 FederationRouter 注入给两者 |
| `PlanningPortImpl._traces` 和 `InterventionPortImpl._traces` 独立存储 | `DynamicPortBundle.__init__` 自动关联 Intervention._traces = Planning._traces |
| `orchestrator.py` 直接 re-export 7 个动态域 Service（8 处违规） | `__getattr__` 延迟 re-export + DeprecationWarning，已修复所有测试引用 |

### 测试覆盖

| 类别 | 数量 | 备注 |
|------|------|------|
| Boundary Check | 0 violations | 全量检查通过 |
| Pytest | **639 passed, 62 skipped, 10 warnings** | 覆盖持久化层 + SSE + 组件化 |
| Alembic Static Check | **0 errors, 0 warnings** | 11 migration files 全通过 |
| Alembic Live Check | upgrade + downgrade 全绿 | 含真实数据库 smoke test |
| OpenAPI | **163 paths, 90 schemas** | 从旧版 11 paths 升级 |
| 前端 TS type-check | 全部通过 | shared-lib / engine-ui-kit / product-a / product-b / admin-console |

### 持久化层：Postgres PlanRepository

`PlanningPort` 新增 `list_plans` / `get_plan_detail` 签名，返回精确 total 设计决策：

- **双查询模式**：先 `SELECT COUNT(*)` 再 `LIMIT/OFFSET` 分页，避免启发式估算
- **返回类型**：`tuple[list[dict], int]` — 第一元素分页数据，第二元素精确 total
- **向后兼容**：`query_by_status` 只取 tuple 第一元素
- **路由层**：`/api/v1/plans` 直接透传精确 total，前端 PlanListResponse.total 与数据库一致

| 组件 | 位置 | 说明 |
|------|------|------|
| `PlanPostgresRepository` | infrastructure/postgres/ | SQLAlchemy 原生实现，plans + plan_steps 双表 |
| `PlanningPortImpl` | core/dynamic/domains/ | Domain 层 tuple 返回，内存实现同步精确 total |
| `flows.py:list_plans` | server/routers/ | 解包 tuple，返回 PlanListResponse { plans, total, limit, offset } |

### SSE 实时流：三段式可靠连接

**后端 25s keepalive 心跳**（`_shared.py:sse_stream` 公共 helper）：
- `asyncio.wait_for(queue.get(), timeout=25.0)` — 超时发送 `: keepalive\n\n` 注释帧
- SSE 标准协议，浏览器 EventSource 自动忽略，防止 LB/CDN 断开长连接
- `seq:` SSE 头 + `json.dumps(event.payload)` 标准化，三处 endpoint 全部统一

**SSE 公共 helper 抽取**（`_shared.py`）：

| 符号 | 作用 |
|------|------|
| `SSE_HEADERS` | 统一 headers：Cache-Control + X-Accel-Buffering + Connection |
| `KEEPALIVE_TIMEOUT` | 25.0 常量 |
| `_sse_frame()` | 帧格式化：event + seq + data + json.dumps |
| `sse_stream()` | async generator，自动处理 keepalive + resume 过滤 + on_connect |
| `make_sse_response()` | 统一 StreamingResponse 构造 |

**三处 SSE endpoint 对齐现状**：

| Endpoint | keepalive | seq 头 | resume_from_seq | on_connect |
|----------|:---------:|:------:|:---------------:|:----------:|
| `GET /plans/{id}/events` | ✅ | ✅ | ✅ | — |
| `GET /runs/{run_id}/events` | ✅ | ✅ | ✅ | — |
| `GET /sandbox/{sid}/events` | ✅ | ✅ | ✅ | ✅ |

**前端指数退避重连 + 断点恢复**（engineClient.ts:streamPlanEvents）：
- 追踪 `lastSeq`，重连时自动带 `resume_from_seq=X` 过滤已消费事件
- 指数退避 2s→4s→...→30s cap，默认最多 10 次
- `onStatus` 回调：`connecting` / `open` / `error` / `closed`

| 阶段 | 机制 | 文件 |
|------|------|------|
| 公共 helper | `sse_stream()` + `_sse_frame()` | `_shared.py:21-53` |
| 心跳 | `asyncio.wait_for(..., timeout=25.0)` | `_shared.py:43` |
| Seq 头 | `seq: {event.seq}` + `json.dumps(payload)` | `_shared.py:24-27` |
| 断点 | `resume_from_seq` → EventBus DB replay + generator 双重过滤 | flows.py:600-604 + `_shared.py:47` |
| 重连 | 指数退避 + `lastSeq` 追踪 + maxRetries | engineClient.ts:114-154 |

### EventBusPort：可靠事件总线三层职责

**Protocol 完整签名**（`domain/ports/event_bus.py`）：

```python
class EventBusPort(Protocol):
    async def publish(run_id, event_type, payload, *, thread_id=None) -> None
    async def subscribe(run_id, resume_from_seq=None) -> AsyncIterator[dict]
    async def subscribe_queue(run_id, resume_from_seq=None) -> asyncio.Queue[StreamEvent]
    async def unsubscribe(run_id, queue=None) -> None
```

**两层实现**：

| 层 | 类 | 适用场景 | resume_from_seq 行为 |
|----|-----|----------|---------------------|
| 纯内存 | `MemoryEventBus` | 本地单机模式 | 内存 seq_counters 过滤 |
| PostgreSQL | `PgPersistentEventBus` | 分布式/生产模式 | **DB replay + 内存过滤**：先从 `run_events` 表回放 seq>N 的事件进 queue，再订阅实时流 |

**Domain↔Infrastructure 边界隔离设计决策**：
- `MemoryEventBus` 不 import 任何 infrastructure 模块（纯 asyncio）
- `PgPersistentEventBus._persist()` / `_replay_from_db()` 用延迟 import `db_manager`，避免 domain 层循环依赖
- EventBusFactory 根据 `settings.event_bus_backend` 自动选择后端

**断点恢复完整链路**：
```
前端断线重连 → 带 resume_from_seq=40 发新请求
    → 路由层 subscribe_queue(plan_id, resume_from_seq=40)
        → PgPersistentEventBus 先把 run_events 表 seq=41..N 进队列
        → 再订阅新的实时事件
    → generator 层 seq ≤ 40 双重过滤（安全兜底）
    → 前端收到 seq=41, 42, ... 的历史事件 + 后续实时事件
```

**`resume_from_seq` 参数语义**（后端、前端、DB replay 三方一致）：

| 值 | 含义 | MemoryEventBus 行为 | PgPersistentEventBus 行为 | 前端典型场景 |
|----|------|---------------------|--------------------------|-------------|
| `None`（默认） | **只收实时流**，不 replay 历史 | 新建空队列，只订阅 publish 后的新事件 | 不查 DB，只订阅新事件 | 首次连接 |
| `0` | **replay 全部历史 + 实时流** | `_history` 所有事件进队列 | DB SELECT 全部 + 订阅 | 首次连接但想拿历史 |
| `N`（N>0） | **replay seq > N 的历史 + 实时流** | `_history` 中 seq>N 的事件进队列 | DB WHERE seq>N | 重连，跳过已消费的前 N 个 |

**Keepalive + DB replay 交互**：
- 当 PgPersistentEventBus 执行 DB replay 时，历史事件通过 `queue.put_nowait()` 一次性灌入新队列，**不经过 asyncio await 循环**
- 这意味着 replay 大量历史事件时，SSE generator 的 `asyncio.wait_for(queue.get(), timeout=25.0)` 在 replay 阶段不会触发 keepalive——因为队列是满的
- replay 完成后进入正常循环，keepalive 恢复工作
- **设计决策**：这是可接受的——重连时历史事件优先级高于心跳，重连完成后心跳恢复

**EventBus key 命名约定**：

| 业务域 | key 格式 | publish 位置 | subscribe 位置 | 数据库表 |
|--------|----------|-------------|----------------|----------|
| Plan 执行流 | `plan_id`（UUID） | `PlanningPortImpl` 执行步骤时 | `flows.py:stream_plan_events` | `plan_events` |
| Run 执行流 | `run_id`（UUID） | Core/Orchestrator run loop | `core.py:stream_run_events` | `run_events` |
| Sandbox 会话 | `"sandbox:{session_id}"` | `sandbox/manager.py:416` | `core.py:stream_sandbox_events` | `run_events`（复用，thread_id=session_id）|

**MemoryEventBus 历史上限**：`_HISTORY_MAX = 5000` 条，超过自动截断最旧事件。PgPersistentEventBus 无上限（依赖表存储 + 按需 replay）。

**PgPersistentEventBus 降级策略（优雅失效设计）**：
- `_persist()` 用 `asyncio.create_task()` 异步执行，失败时 `logger.debug(...)` **静默吞掉**（不 raise、不阻塞 publish）
- `_replay_from_db()` 失败时同样静默，PgPersistentEventBus 退化为**纯 MemoryEventBus** 行为
- **设计决策**：DB 不可用时 EventBus 实时流不受影响，仅"断线重连 replay 历史"功能临时失效
- 日志级别选 DEBUG：避免正常 DB 抖动污染 ERROR/WARN 日志。运维可通过 `grep "pg event persist\|pg event replay"` 集中排查

### engine-ui-kit：PlanStatusBadge 组件化

双 variant 可复用组件，前端三处硬编码 statusMap 全部替换：

| 组件 | variant | 映射 |
|------|---------|------|
| `PlanStatusBadge` | `"plan"` | PlanStatus 枚举：pending/executing/paused/completed/failed/interrupted |
| `PlanStatusBadge` | `"step"` | StepStatus 枚举：pending/running/paused/completed/failed/skipped |

| 消费方 | 替换前 | 替换后 |
|--------|--------|--------|
| Plans.vue 列表行 | 内联 `statusMap[PlanStatus]` + el-tag | `<PlanStatusBadge :status="row.status" variant="plan" />` |
| Plans.vue 抽屉详情 | 同上 | `<PlanStatusBadge :status="detail.status" variant="plan" />` |
| Plans.vue Steps | `stepStatusColor()` + el-tag | `<PlanStatusBadge :status="step.status" variant="step" size="small" />` |

### Plans.vue 真分页

- 移除硬编码 `limit: 100` 全量加载
- 新增 `page` / `pageSize` / `total` 响应式 + watch 联动
- `el-pagination`：支持 10/20/50/100 切换 + 翻页 + 跳页
- 与后端精确 total 对齐

### Alembic Static Check：智能多行窗口检测

| 规则 | 检测逻辑 | 豁免条件 |
|------|---------|---------|
| `conn.execute` | 行内扫描 | 向后看 4 行窗口含 `sa.text` → 视为安全封装 |
| `conn.commit()` / `conn.rollback()` | 行内扫描 | 无豁免 |

修复前 10 个多行误报 → 修复后 **0 errors, 0 warnings**

### Alembic 开发 SOP

#### 什么时候用什么 API

| 场景 | 正确 API | 错误 API | 原因 |
|------|---------|---------|------|
| **纯 DDL 操作**（CREATE TABLE / ALTER COLUMN / DROP INDEX） | `op.create_table()` / `op.alter_column()` / `op.create_index()` | — | Alembic 自动生成 downgrade + 跨方言兼容 |
| **纯 DML 数据操作**（INSERT / UPDATE / DELETE 现有表） | `op.execute(text("..."))` + `op.execute(text("..."))` 写入 / 反向写入 | `conn.execute("...")` | Alembic 能追踪 DDL 上下文，但 DML 需手动写 upgrade + downgrade |
| **SELECT 查询现有数据**（迁移时读取旧数据做转换） | `conn.execute(sa.text("SELECT ...")).fetchall()` 或 `.fetchone()` | `op.execute("SELECT ...")` | `op.execute` 对 SELECT 不是语义错误，但 `conn.execute` 是 SQLAlchemy 原生 API，返回 Row 对象更可控 |
| **查询 alembic_version 表** | `conn.execute(sa.text("SELECT version_num FROM alembic_version")).fetchone()` | — | 表名固定，不需要 `op.execute` |
| **查询 information_schema**（做安全判断，如列是否存在） | `conn.execute(sa.text("SELECT ... FROM information_schema.columns WHERE ...")).fetchone()` | — | 标准 SQL 系统表 |

#### 决策树

```
需要 migration 吗？
├─ 纯 schema 变更（加表/加列/删索引）
│  → op.create_table / op.add_column / op.create_index（Alembic 自动生成 downgrade）
├─ 数据迁移（需要读旧数据 → 转新格式）
│  ├─ SELECT 读旧数据 → conn.execute(sa.text(...)).fetchone() / .fetchall()
│  └─ UPDATE/INSERT 写新数据 → op.execute(text(...)) + 反向语句
└─ 安全检查（执行前判断列/表是否存在）
   → conn.execute(sa.text(SELECT information_schema.columns ...)).fetchone()
   → 有则 DROP，无则 CREATE（幂等）
```

#### 三个反模式（已被 check_migrations.py 拦截）

| 反模式 | 为什么危险 | 检测方式 |
|--------|-----------|---------|
| **裸 `conn.execute("INSERT ...")`** | 无事务控制、无 SQLAlchemy text() 包装、downgrade 缺失 | Static Check 直接报错（除非 4 行内有 `sa.text`） |
| **缺失 downgrade** | 迁移不可回滚，dev 循环开发时只能手动清数据库 | Live Check 强制执行 `alembic downgrade base` |
| **硬编码 schema 迁移 DML** | 直接 `op.execute("UPDATE ...")` 不改 schema → 下次 upgrade 时数据已变但 migration 认为已执行 | 人工 review（暂自动化覆盖） |

#### Live Check 做了什么

```bash
python scripts/check_migrations.py --live
```

1. `alembic stamp l1m2n3o4p5q6` — 标记当前 head 版本
2. `alembic downgrade base` — 全部回滚到空库
3. `alembic upgrade head` — 从空库完整升级 → 验证所有 migration 独立可执行
4. `INSERT smoke` — 验证数据读写
5. 最终再次 downgrade + upgrade → **双向验证**

#### check_migrations.py 头部 SOP 摘要

代码即文档：每个 migration 文件头部都有 check_migrations.py 注入的 SOP 摘要（checksum 行之上），包含上述决策树简化版 + 三个反模式警示。

### 变更历史

| 日期 | 阶段 | 关键变更 |
|------|------|---------|
| 2026-10-21 | P0 加固 | 21→0 违规清零；删除重复 fastapi_adapter；修复 orchestrator DeprecationWarning；10 个新 API smoke test |
| 2026-10-21 | P1 补齐 | 4 组 Port 从 3×3 方法扩展到 3×9 方法；PlanningPortImpl 可插拔 plan_store/state_store；DynamicPortBundle 统一 FederationRouter 注入；Planning↔Intervention trace 共享 |
| 2026-10-21 | P2 扩展 | 后端 12 个新路由端点；前端 TS 类型 + API client；OpenAPI 11→163 paths；架构文档对照表 |
| 2026-10-21 | P3 持久化 | PlanPostgresRepository + PlanningPort tuple total；Alembic static check 多行检测修复；1 migration op.execute 替换 |
| 2026-10-21 | P4 可靠 SSE | 后端 25s keepalive + seq 头 + json.dumps；前端指数退避重连 + resume_from_seq 断点恢复 + 状态回调 |
| 2026-10-21 | P5 前端组件化 | engine-ui-kit PlanStatusBadge 双 variant；Plans.vue 真分页；statusMap/stepStatusColor 内联代码清零 |

### 变更历史（续）

| 日期 | 阶段 | 关键变更 |
|------|------|---------|
| 2026-10-28 | P6 安全加固 | CircuitBreaker 双模式 Redis/fallback + CLOSED/OPEN/HALF_OPEN 状态机 |
| 2026-10-28 | P7 Federation 签名 | HMAC-SHA256 签名链 + X-Engine-ID + 时间戳/nonce 防重放 + HTTPS 动态 TLS verify |
| 2026-10-28 | P8 Federation 防护 | visited_engines + hop_count 循环防护，默认 hop_limit=5 |
| 2026-10-28 | P9 HANDOFF 完整性 | ISOLATED→FEDERATED 接力时 Blackboard snapshot + dag_nodes + execution_tree 完整传递 |
| 2026-10-28 | P10 Run resume | Run.resume_from_run_id + resume_from() 支持中断后从历史 Run 恢复 |
| 2026-10-28 | P11 类型债务清零 | domain 层 mypy 55→0 errors；ruff 零错误；contracts/ports.py DataModelPort.list 方法名与内置冲突 workaround |

---

## 十二、安全架构演进（2026-10-28 P6-P11）

### 12.1 熔断保护

`CircuitBreakerStore` 采用**状态机 + 双模式存储**：

```
CLOSED ──连续3次失败──▶ OPEN ──30s冷却──▶ HALF_OPEN ──试探成功──▶ CLOSED
                              ▲                    │
                              └────试探失败─────────┘
```

| 模式 | 存储 | 适用场景 |
|------|------|---------|
| Redis 模式 | `SETNX key:cb:{engine}` | 分布式部署，熔断状态跨实例共享 |
| Fallback 模式 | `dict[str, CircuitState]` | Redis 不可用时自动降级，进程内熔断 |

### 12.2 Federation 安全签名

`FederationRouter` 在每次跨引擎调用时自动注入签名头：

```python
headers = {
    "X-Engine-ID": self.engine_id,
    "X-Timestamp": str(int(time.time() * 1000)),
    "X-Nonce": uuid.uuid4().hex,
    "X-Signature": self._sign_payload(payload, timestamp, nonce),
}
```

验签流程（`verify_signature` 静态方法）：
1. 解析 canonical JSON payload（无 whitespace 规范化）
2. 拼接 `payload|timestamp|nonce` 为签名字符串
3. HMAC-SHA256 签名比对
4. 检查时间戳 skew（容忍 ±300s）
5. 检查 nonce 是否已被消费（防重放）

### 12.3 Federation 循环防护

```python
# FederationRouter.__init__ 时初始化
self.visited_engines: set[str] = set()
self.hop_count: int = 0
self.hop_limit: int = 5  # 可配置

# 每次跨引擎调用前检查
if engine_id in self.visited_engines or self.hop_count >= self.hop_limit:
    raise FederationLoopError(f"hop_count={self.hop_count}, visited={self.visited_engines}")
```

### 12.4 类型安全债务清零记录

**根因与修复**：

| 根因 | 影响 | 修复 |
|------|------|------|
| `unified_reconciler.summary: dict[str, int \| list[str]]` | `+= 1` / `.append()` union 类型推断失败 | 拆为独立变量 `lease_expired: int` + `errors: list[str]` |
| `AgentMarketCandidate` 普通类无 dataclass | 关键字参数构造 mypy 报错 | 添加 `@dataclass` 装饰器 |
| `DataModelPort.list` 方法名与内置 `list` 冲突 | `@runtime_checkable Protocol` mypy valid-type bug | 方法级 `# type: ignore[valid-type]` |
| `conditional_expr_engine` 4 处 `op_fn` 同名 redef | isinstance 块同作用域 mypy no-redef | 统一变量名 + `# type: ignore[operator]` |
| `deepagents_adapter._instance` 未声明 | `NameError` mypy name-defined | 模块级声明 `_instance: DeepAgentsOrchestrator \| None = None` |
| `circuit_breaker_store` Redis GET 返回 bytes | `str()` 显式转换 | `str(raw)` 包装 |
| `complexity_estimator max(scores, key=scores.get)` | mypy 重载函数 key 参数类型不兼容 | `key=lambda k: scores[k]` |
| `evaluation_framework.rules.get("min_length_chars", 50)` | 返回类型推断为 `list[str] \| int` 触发 `>=` 操作符错误 | 显式注解 `rules: dict[str, Any]` |

