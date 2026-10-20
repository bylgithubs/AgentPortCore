# 实施方案：三层六边形 + 多Port组 + Core内部动态核心域

> 定位：纯架构实施方案，不含具体实现
> 场景：多前端 + 多产品 + 多引擎 + 多Agent自主规划（解决用户复杂问题）

---

## 一、核心定位

**动态规划 / 多Agent协作是「核心业务规则」，属于 Domain Core 内部的动态核心域。**

---

## 二、架构总览

### 2.1 垂直层级（3层，调用链最大深度=2）

```
┌─────────────────────────────────────────────────────────────┐
│ [Layer 1]  Adapter Layer（硬边界外）                          │
│  角色：协议转换器                                              │
│  约束：仅做协议转换，零业务逻辑                                │
│  槽位：                                                       │
│  ├─ 入站Port组（按前端分裂：WebPort, MobilePort, A2APort...）│
│  ├─ 入站干预Port组（暴露动态规划的可观测/干预能力，按前端）   │
│  └─ 出站Port组（按外部依赖分裂：LLMPort, StoragePort, ...）  │
└───────────────────────────────┬─────────────────────────────┘
                                │ 硬边界1：仅允许通过Layer 2的Facade Port交互
┌───────────────────────────────▼─────────────────────────────┐
│ [Layer 2]  Application Facade Layer（六边形内）               │
│  角色：静态编排 + 共享上下文提供者                              │
│  约束：零动态规划逻辑，零核心规则访问                          │
│  槽位：                                                       │
│  ├─ 静态编排槽位（多产品确定性组合：ProductA_Facade, ...）   │
│  └─ 共享上下文槽位（Layer 2内部实现，为Layer 3动态域提供运行时上下文）│
└───────────────────────────────┬─────────────────────────────┘
                                │ 硬边界2：仅允许通过Layer 3的【稳定核心域Port组 / 动态核心域Port组】交互
┌───────────────────────────────▼─────────────────────────────┐
│ [Layer 3]  Domain Core Layer（六边形内，核心1层）             │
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
```

### 2.2 三个硬边界的协议约束

| 硬边界 | 位置 | 约束协议 | 违规后果 |
|--------|------|---------|---------|
| **硬边界1** | Layer 1 ↔ Layer 2 | Adapter 只能依赖 Layer 2 的 Facade Port Protocol | 静态检查可捕获 |
| **硬边界2** | Layer 2 ↔ Layer 3 | Application 只能依赖 Layer 3 的稳定/动态 Port组 Protocol | 静态检查可捕获 |
| **硬边界3** | Core 内部稳定域 ↔ 动态域 | 动态域只能依赖稳定域的唯一Port组，不能直接操作稳定域内部 | 静态检查可捕获 |

---

## 三、横向槽位定义（6个变化轴的唯一归属）

### 3.1 变化轴正交映射表

| 变化轴 | 所属层级 | 所属槽位 | 扩展方式 | 跨层修改 |
|--------|---------|---------|---------|---------|
| **多前端** | Layer 1 | 入站Port组 | 横向新增Port组 | 零 |
| **多产品** | Layer 2 | 静态编排槽位 | 横向新增Facade | 零 |
| **多引擎** | Layer 3 稳定核心域 | Domain Service槽位 | 横向新增Service | 零 |
| **多Agent自主规划** | Layer 3 动态核心域 | Port组横向扩展 | 新增Port组 | 零 |
| **用户干预** | Layer 1 + Layer 3 | 入站干预Port组 + 动态域干预接入Port组 | 横向新增 | 零 |
| **运行时观测** | Layer 3 动态核心域 | 动态域内部暴露 | 内部扩展 | 零 |

### 3.2 横向槽位正交性

```
        Layer 1        Layer 2        Layer 3 稳定域     Layer 3 动态域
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
| **被谁依赖** | Layer 2 Application Facade + Layer 3 动态核心域 | Layer 1 Adapter（通过Layer 2间接调用） |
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

## 五、Layer 1 Adapter层详解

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

为Layer 3动态核心域提供运行时上下文的初始化和销毁能力（Layer 2内部实现，不涉及动态规划逻辑本身）。

### 6.3 严格禁止

- ❌ 禁止包含动态规划逻辑
- ❌ 禁止直接调用Layer 3稳定核心域的内部Entity/Service
- ❌ 禁止绕过Layer 3的Port组直接访问基础设施

---

## 七、场景硬要求完整覆盖

| # | 场景硬要求 | 对应槽位 |
|---|-----------|---------|
| 1 | 多前端独立扩展 | Layer 1入站Port组 — 新增前端仅需扩展Adapter层Port组，零修改其他层 |
| 2 | 多产品完全隔离 | Layer 2静态编排槽位 — 产品A的Facade修改完全不影响产品B |
| 3 | 多引擎可替换 | Layer 3稳定域Domain Service — 引擎替换仅修改稳定域Service实现，零修改上层 |
| 4 | 跨产品组合 | Layer 2静态编排槽位 — 任意产品Facade可自由组合任意引擎 |
| 5 | 模糊输入→结构化（迭代式精炼） | Layer 3动态域 Port组1 + Port组3 — PlanGeneratorPort + IntentExtractorPort |
| 6 | 动态计划修改（运行时插入/删除/调整） | Layer 3动态域 Port组1 — PlanModifierPort |
| 7 | 多Agent协作（协商/拆解/聚合） | Layer 3动态域 Port组2 — AgentNegotiatorPort + TaskDecomposerPort + ResultAggregatorPort |
| 8 | 运行时上下文（核心级共享，所有Agent读写一致） | Layer 3动态域 Port组2 — SharedContextPort |
| 9 | 干预可观测+可回滚+不穿透核心规则 | Layer 3动态域 Port组4 — ExecutionTracerPort + InterventionPort + RollbackPort |
| 10 | 核心规则稳定性（动态域高频修改零影响） | Layer 3稳定域唯一Port组 — 动态域高频修改完全不影响稳定域规则 |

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
| 新增前端（如企业微信） | Layer 1 入站Port组横向新增 WeComPort | 仅 Layer 1 | 零 |
| 新增产品（如财务报表） | Layer 2 静态编排槽位横向新增 FinanceReport_Facade | 仅 Layer 2 | 零 |
| 新增引擎（如自研知识引擎） | Layer 3 稳定核心域 Domain Service横向新增 KnowledgeEngineService | 仅 Layer 3 稳定核心域 | 零 |
| 新增动态规划能力（如多轮对话式规划） | Layer 3 动态核心域 横向新增 DialoguePlanningPort组 | 仅 Layer 3 动态核心域 | 零 |

---

## 十、落地检查清单

| 检查项 | 要求 | 验证方式 |
|--------|------|---------|
| ✅ 垂直层级数 = 3 | Layer 1 Adapter / Layer 2 Application / Layer 3 Core | 代码目录结构 |
| ✅ 硬边界数 = 3 | Adapter↔Core + Application↔Domain + Core内部域隔离 | Port Protocol 定义位置 |
| ✅ Core内部横向分裂 | 稳定核心域 + 动态核心域 并列无垂直依赖 | Domain Service 组织方式 |
| ✅ 稳定域唯一Port组 | 对外只有一个Facade Port组 | import 路径检查 |
| ✅ 动态域四个Port组 | 规划/协作/映射/干预 | import 路径检查 |
| ✅ Layer 1 零业务逻辑 | 仅协议转换 | 代码审查 |
| ✅ Layer 2 零动态逻辑 | 仅静态编排 | 代码审查 |
| ✅ 动态逻辑全部在Core内部 | 规划/协作/映射/干预全部在Layer 3动态域 | import 路径检查 |
| ✅ Core零外部依赖 | 无任何上层import | import 静态分析 |
| ✅ 干预不穿透稳定域 | InterventionPort 仅修改动态域计划 | 代码审查 + 测试用例 |

---

## 十一、与AgentHexCore项目的映射

### 11.1 现有结构 → 目标结构

| 现有位置 | 目标位置 | 说明 |
|---------|---------|------|
| `contracts/` | Layer 1 Adapter Port组 | contracts 作为入站Port组的协议定义层 |
| `engine/agents/` | Layer 3 稳定核心域 Domain Service | AgentRegistry/Router 属于稳定域的引擎路由 |
| `engine/agents/chatbot/graph.py` | Layer 3 稳定核心域 Domain Service（Agent实现） | ChatbotAgent 是 AgentEngine 稳定域的具体实现 |
| `engine/agents/subagent/graph.py` | Layer 3 动态核心域 Port组实现 | SubAgent 的动态调度属于动态域协作能力 |
| `engine/planning/` | Layer 3 动态核心域 Port组 | 动态规划逻辑集中在此 |
| `apps/product_a/` | Layer 2 静态编排槽位 | ProductA_Facade 作为静态编排入口 |
| `apps/product_b/` | Layer 2 静态编排槽位 | ProductB_Facade 独立演进 |
| 基础设施层（postgres/llm） | Layer 1 出站Port组实现 | 通过 Port Protocol 被 Core 调用 |

### 11.2 渐进式迁移步骤

| 步骤 | 内容 | 风险 |
|------|------|------|
| **Step 1** | 在Layer 3 Core内部识别并标记"稳定域Service"和"动态域Service" | 低（仅标记，不改代码） |
| **Step 2** | 为稳定域创建唯一Port组Facade Protocol | 低（新增Protocol，旧Service不动） |
| **Step 3** | 为动态域创建四个Port组Protocol | 低（新增Protocol，旧Service不动） |
| **Step 4** | 迁移Layer 2 Application层，仅保留静态编排，移除动态逻辑 | 中（需修改调用路径） |
| **Step 5** | 迁移Layer 1 Adapter层，确保所有Port组独立 | 低 |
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