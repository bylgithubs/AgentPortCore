# AgentPortCore 配置治理架构方案：Nacos 运行时治理 + Langfuse 版本与评测基线（控制面/数据面分离）

> 版本：v1.0  日期：2026-12-12  状态：候选方案（待评审）
> 定位：为后续方案评估、优化做准备。本文档固化架构决策、角色边界、配置信息安排与三阶段实施计划，不立即改代码。
> 选型策略：官方优先，自研兜底/补全；采纳更优实现，删除旧代码，不允许新旧两套并存；后端为主、前端适配；同时支持生产、开发、本地 PyCharm 调试三环境。

---

## 0. 背景与目标

### 0.1 现状

当前 AgentPortCore 的 Agent 配置信息分散在三类载体，且 Langfuse 上的 Prompt/Skill 仅作为单向展示副本：

| 配置类型 | 当前权威源 | 当前 Langfuse 角色 | 运行时是否从 Langfuse 读取 |
|---------|-----------|-------------------|---------------------------|
| Agent system prompt（9 个人设） | 代码 `prompt_registry.py` + DB `agent_prompts_v20`（seed） | `eval/scripts/sync.py` 单向镜像为版本化副本 | ❌ 不读取 |
| Skill（声明 + 可执行代码） | 本地 `agents/skills/**/skill.yaml` + Python 入口；seed 同步到 Langfuse | `sync_skills_to_langfuse.py` 注册 7 个版本化副本 | ❌ 不读取 |
| 运行时治理参数（限流/熔断/启停/模型路由/超时等） | 配置文件 / DB / 环境变量 | 无 | ❌ 无配置中心 |

`sync.py` 明确约定「Git 单向权威源，平台仅做版本化与在线复用，绝不反向覆盖本地」。Langfuse SDK v5 已接入 trace/score 上报，`run_attributes_context` 支持 trace 级 metadata 透传。评测门禁 `eval/scripts/run_experiment.py` 已实现「测量与决策解耦、本地离线先算、平台只负责测量留痕、exit code 阻断、平台不可用默认 fail-closed + 显式放行留审计」的四层防护。项目暂无 CI 流水线（无 `.github/workflows/`）。

### 0.2 问题

1. **Prompt/Skill 在 Langfuse 仅为查看面板**，不驱动运行时，版本变更无在线生效能力，也无门禁保护。
2. **运行时治理参数无配置中心**，调参需改配置发版，缺少热更新、灰度、回滚、审计。
3. **缺少 prompt 版本与 trace/score 的归因关联**，无法在 Langfuse 回答「这条 trace/分数是哪个 prompt 版本跑出来的」，跨版本评测基线对比不成立。

### 0.3 目标

建立「控制面 / 数据面 / 门禁面」三层分离的配置治理架构：

1. **Nacos 为运行时控制面**：承载运行时治理参数，热推送、灰度、回滚、审计。
2. **Langfuse v4 为版本与评测数据面**：独立承载 Prompt/Skill 不可变版本与评测基线（dataset / score / experiment）。
3. **CI 门禁面**：变更 Prompt/Skill 时先跑 Langfuse Dataset 离线评测，门禁不通过不允许移动 `production` label；Trace 与评估结果回写 Langfuse。
4. **运行时 Prompt/Skill 从 Langfuse 拉取 + SDK 本地缓存 + fallback 兜底**，不直写业务 DB，保持 Langfuse 挂了业务不中断。
5. **通过版本 ID 关联**两系统：运行时 pin 的 prompt/skill 版本写入 Langfuse trace metadata，支撑跨版本归因与评测基线对比。
6. **保持 Git 为权威源**（路径甲），不牺牲可复现与 PR 评审；不允许双权威并存。

---

## 1. 业界事实依据（2026）

| 事实 | 来源 |
|------|------|
| Langfuse SDK v5 客户端缓存是一等能力：`LANGFUSE_PROMPT_CACHE_DEFAULT_TTL_SECONDS`（默认 60s）、启动预取（pre-fetch）、`fallback` 兜底；官方明确设计目标为「Langfuse 临时不可用时应用照常运行」 | [Langfuse 缓存文档](https://langfuse.com/docs/prompt-management/features/caching)、[FAQ](https://langfuse.com/faq/all/old-prompt-version-caching) |
| Langfuse Prompt 为「versioned object」，用 `production`/`staging` 等 label（指向特定版本的指针）实现「部署与回滚是移动 label 而非改代码」 | [Langfuse 工程博客](https://langfuse.com/resources/engineering/prompt-management-at-scale) |
| Nacos 3.x 把 AI Registry 升为一等能力，统一管理 MCP Server / Agent / Prompt / Skill / AgentSpec 五类资源，共享命名空间隔离、RBAC、版本、审计 | [Nacos AI Registry](https://nacos-group.github.io/ai-registry/)、[Nacos 概览](https://nacos.io/docs/latest/overview/) |
| Protected Labels / project-level RBAC 在 Langfuse 自托管免费版可能不可用（属 Self-Hosted Enterprise） | [Atlan 2026 框架](https://atlan.com/know/ai-agent/centralized-prompt-management-for-enterprise/) |

> 关键判断：正是因为 SDK 缓存 + fallback 是官方一等能力，「运行时从 Langfuse 拉 prompt 内容」才是官方支持的可用模式，而非高风险反模式。本方案建立在该事实之上。

---

## 2. 角色定位与职责边界

### 2.1 三系统总览

```
┌──────────────────────────────────────────────────────────────────────┐
│                         Git（唯一权威源）                             │
│  prompt_registry.py / agents/skills/**/skill.yaml / 治理参数默认值   │
│  → PR 评审、可复现、三环境一致、fallback 兜底来源                      │
└───────────────┬──────────────────────────────────┬───────────────────┘
                │ 发布管道 push（单向）              │ 发布管道 push（单向）
                ▼                                   ▼
┌───────────────────────────┐          ┌──────────────────────────────┐
│  Nacos（运行时控制面）      │          │  Langfuse v4（版本/评测数据面）│
│  · 治理参数（热生效）        │ 版本ID   │  · Prompt/Skill 不可变版本     │
│  · production label 指针    │ 关联     │  · Dataset / Score / Experiment│
│  · 命名空间：dev/stg/prod   │◄────────►│  · Trace（含版本 metadata）    │
│  · 灰度/回滚/审计            │          │  · Protected label（门禁）     │
└─────────────┬─────────────┘          └──────────┬───────────────────┘
              │ 长轮询热推送 + 本地快照兜底         │ SDK 缓存拉取 + fallback
              ▼                                    ▼
┌──────────────────────────────────────────────────────────────────────┐
│                  Engine 运行时（Agent 执行）                          │
│  · 启动预取：治理参数 + prompt/skill 版本（pin 住当前 run）            │
│  · run 全程不再重拉，版本 ID 写入 trace metadata                      │
│  · 双依赖都挂 → 用 Git 提交的兜底 prompt + 默认治理参数 fail-open      │
└──────────────────────────────────────────────────────────────────────┘
```

### 2.2 角色定位

| 系统 | 定位 | 是运行时关键依赖？ | 挂了的影响 |
|------|------|-------------------|-----------|
| **Git** | 唯一权威源 + fallback 兜底来源 + 评审门禁 | 否（构建期） | 不影响运行时 |
| **Nacos** | 运行时控制面：治理参数热治理 + production label 指针 | 是（但有本地快照兜底） | 降级到 last-known-good 快照 / 默认值，不中断业务 |
| **Langfuse** | 版本与评测数据面：Prompt/Skill 不可变版本 + 评测基线 + Trace 归因 | 是（但有 SDK 缓存 + fallback） | 降级到缓存命中 / Git 兜底 prompt，不中断业务；trace 上报 best-effort 丢弃 |

### 2.3 功能范围划分（明确「做什么 / 不做什么」）

#### Nacos 做什么
- 运行时治理参数：限流阈值、熔断开关、agent 启停、模型路由、超时重试、并发上限、灰度比例、特性开关（feature flag）。
- Prompt/Skill 的 **活动版本指针**（哪个版本是 `production` / `staging` / `canary`），作为运行时取版本的快速索引。
- 命名空间隔离 dev / staging / production；配置热推送（长轮询监听）、灰度发布、回滚、审计、权限。
- 后续可选：接入 Nacos 3.x AI Registry 统一纳管 Agent/MCP/Skill 注册发现（本方案暂不强制，留作演进）。

#### Nacos 不做什么
- 不存 Prompt/Skill 的**内容正文**（正文在 Langfuse；Git 是 fallback 源）。Nacos 只存指针与治理参数。
- 不存 Trace / Score / Dataset / Experiment 等评测时序数据（那是 Langfuse + ClickHouse 的职责）。
- 不作为 Prompt 编辑入口（编辑权威在 Git/PR，见决策 4）。

#### Langfuse 做什么
- Prompt/Skill 的不可变版本注册与内容正文存储（每次变更产生新版本，可对比、可回滚）。
- `production` / `staging` / `canary` label（指向版本的指针），由 CI 门禁通过后移动。
- 评测基线：Dataset、Score、Experiment、Annotation、Trace 的权威存储（单一数据平面）。
- Trace 中记录运行时 pin 的 prompt/skill 版本 ID（metadata），支撑跨版本归因。
- Playground 联调、版本可视化对比。

#### Langfuse 不做什么
- 不直接被运行时在「请求路径上同步阻塞拉取」（靠 SDK 缓存 + 启动预取 + fallback 规避）。
- 不作为运行时治理参数的存储（那是 Nacos）。
- 不作为 Skill 可执行代码的热加载源（见决策 3，安全边界）。

#### Git 做什么
- Prompt/Skill/治理参数默认值的唯一权威源；PR 评审、可复现、三环境一致。
- 部署产物内嵌「最后已知良好」版本，作为运行时 fallback 兜底。
- 归档：CI 移动 label 后回写版本号到 Git 留痕。

---

## 3. Agent 配置信息如何安排

将 Agent 运行所需配置按「可热治理性」与「安全边界」分为三类，分别落到对应系统：

### 3.1 配置分类与归属

| 配置项 | 类型 | 权威源 | 运行时读取 | 可热更新 | 备注 |
|--------|------|--------|-----------|---------|------|
| Agent system prompt（人设/指令模板） | Prompt 内容 | Git（PR 编辑）→ 发布管道推 Langfuse | Langfuse SDK（label=production）+ 缓存 + fallback | ✅ 经门禁后 | run 启动时 pin 版本，全程不重拉 |
| Prompt 变量配置 / 模型参数（temperature 等） | Prompt config | 同上，随 prompt 版本一起存 | 同上 | ✅ 随版本 | Langfuse prompt object 自带 config |
| Skill 声明式配置（描述/标签/能力/参数默认值/启停） | Skill 元数据 | Git → Langfuse Skill 版本 | Langfuse SDK 拉取声明 | ✅ 经门禁后 | 仅声明，不含代码 |
| Skill 可执行代码（Python 入口） | 代码 | Git（随部署产物） | 本地进程内 | ❌ 不热加载 | 安全边界：绝不从远端拉代码执行 |
| 治理参数（限流/熔断/路由/超时/开关/灰度） | 治理参数 | Git 默认值 → Nacos 运行时真值 | Nacos 客户端 + 本地快照 | ✅ 原生热推送 | Nacos 主场 |
| Agent 编排定义（工作流/节点/路由） | 编排 | Git（当前阶段）→ 后续可纳管 | 本地加载 | ⚠️ 暂不热更 | 本方案暂不把编排热治理纳入首阶段 |

### 3.2 数据流（发布 → 生效 → 观测）

```
1) 编辑（权威源）
   开发者改 Git 中的 prompt/skill/治理参数 → PR 评审

2) 发布管道（CI，唯一通道）
   ├─ push 新版本到 Langfuse（不可变版本注册）
   ├─ push 治理参数/版本指针到 Nacos（dev/stg/prod 命名空间）
   ├─ 跑 Langfuse Dataset 离线评测（L1 硬门禁 + L2 judge + L3）
   │    └─ 门禁不通过 → 阻断，不移动 production label，exit code != 0
   └─ 门禁通过 → 调 Langfuse API 移动 production label（唯一通道）
                 → 回写版本号到 Git 归档

3) 运行时生效
   Engine 启动 / 周期预取：
   ├─ 从 Nacos 拉治理参数 + production 指针（长轮询监听变更）
   └─ 从 Langfuse 按 label 拉 prompt/skill（SDK 缓存，TTL 内零延迟）
   每次 Agent run 启动：
   ├─ fetch 并 pin 住本次 run 的 prompt/skill 版本号（不再重拉）
   └─ 把 version_id 写入 trace metadata（版本 ID 关联）

4) 观测与回写
   ├─ Trace / Score / 评估结果 → best-effort 回写 Langfuse
   └─ Langfuse 中可按 prompt_version 筛选 trace/score，做跨版本基线对比

5) 回滚
   Nacos：UI 一键回滚配置版本（原生）
   Langfuse：移动 production label 回旧版本（经 CI 或授权操作）
```

### 3.3 版本 ID 关联（核心价值点）

在 `run_attributes_context(metadata=...)` 调用处，把当前 run 实际生效的版本写入 trace 级 metadata：

```python
trace.metadata = {
    "run_id": run_id,
    "prompt_version": {"role_judge": "v7", "planner": "v3"},   # name -> version
    "skill_versions": {"web_search": "v2", "code_exec": "v5"},
    "nacos_config_rev": 1234,                                    # Nacos 治理参数版本
}
```

效果：Langfuse UI 中每条 trace / 每个 score 都可精确回答「是哪个 prompt/skill 版本跑出来的」，跨版本评测基线对比成立。该点在现有代码基础上几乎零成本（`run_attributes_context` 已支持 metadata 透传）。

---

## 4. 决策记录（落地前必须钉死的 5 件事）

> 以下 5 项为不可模糊的架构决策，任何一项未明确前不得动工。

### 决策 1：`production` label 移动的唯一通道 + Protected Labels 核实

- **决策**：CI 门禁流水线是唯一移动 `production` label 的通道；禁止人工在 Langfuse UI 直接移动。
- **核实项**：开工前核实 Langfuse 自托管免费版是否支持 **Protected Labels（受保护标签）**。
  - 若支持：开启保护，UI 层物理阻止非授权移动，CI 用服务账号移动。
  - 若不支持（据现有资料可能属 Enterprise）：用「CI 独占 API 凭证 + `sync.py diff` 检测非预期 label 漂移并告警」替代，门禁强制力降级为告警拦截，需在 CI 中加漂移检查步骤。
- **依据**：若 label 可被 UI 随手移动，CI 门禁形同虚设。

### 决策 2：run 启动时 pin 版本，全程不重拉

- **决策**：每个 Agent run 启动时一次性 fetch 当前 `production` label 对应的 prompt/skill 版本并 pin 住，run 全程不再重新拉取；pin 住的 `version_id` 写入 trace metadata。
- **理由**：避免长任务中 label 切换导致同一 run 前后用不同版本（版本混用），保证 trace 归因与评测可复现。
- **实现**：在 run 入口（`run_executor.py`）建立版本快照上下文，生命周期覆盖整个 run。

### 决策 3：Skill 仅热拉声明式配置，绝不热加载可执行代码

- **决策**：运行时从 Langfuse 拉取的 Skill 仅限**声明式配置**（元数据、参数默认值、能力描述、启停标签）；Skill 的**可执行 Python 代码**必须随部署产物发布，禁止从远端拉取并执行。
- **理由**：运行时从远端拉代码执行 = 任意代码执行（RCE，Remote Code Execution）安全风险，不可接受。Langfuse Skill Management 版本化的是文件包内容，不等于运行时热加载执行——两者是不同概念。
- **边界标注**：方案中「Prompt/Skill 从 Langfuse 拉取」的 Skill 部分，仅指声明式配置。

### 决策 4：权威源选路径甲——Git 仍是权威，Langfuse 是版本化服务层

- **决策**：采用路径甲。编辑发生在 Git/PR；CI 把新版本推到 Langfuse → 跑门禁 → 通过后移动 `production` label → 回写 Git 归档。不采用路径乙（Langfuse UI 为编辑权威）。
- **理由**：与现有 `sync.py`「Git 单向权威」约定兼容，保留 PR 评审、可复现、三环境一致；热更新能力通过「CI 自动推版本 + 移 label」获得，不牺牲治理。
- **不允许**：Git 与 Langfuse UI 同时作为编辑权威（双权威并存会打架）。

### 决策 5：双依赖统一 fail-open 降级语义

- **决策**：Nacos 与 Langfuse 两个运行时外部依赖，统一约定 **fail-open 到 last-known-good / fallback，绝不 fail-closed 中断主流程**。
  - Nacos 不可达 → 用本地持久化快照（客户端缓存）；快照为空 → 用 Git 提交的默认治理参数。
  - Langfuse 不可达 → 用 SDK 内存缓存命中；缓存未命中 → 用部署产物内嵌的 Git 兜底 prompt（`prompt_registry.py` / 本地 skill.yaml）。
  - Trace / Score 上报 → best-effort，失败丢弃不阻塞（与现有原则一致）。
- **冷启动约定**：缓存空 + 双依赖都挂时，用 Git 提交的兜底 prompt + 默认治理参数启动，保证 agent 可用，降级痕迹可观测（日志/指标）。
- **理由**：与项目现有「Langfuse 不可达不影响业务」原则一致；运行时关键依赖必须有降级，避免单点拖垮主流程。

---

## 5. 三阶段实施计划

> 原则：先控制面、后数据面；先治理参数、后内容热更新；每阶段独立可验证、不破坏现有能力；先建后删，不允许新旧两套并存。

### 阶段一：Nacos 接管运行时治理参数（低风险、高收益，不碰 Langfuse）

**目标**：运行时治理参数从配置文件/DB 迁到 Nacos，获得热推送、灰度、回滚、审计。

**范围**：
1. 引入 Nacos 客户端（命名空间 dev / staging / production 三环境）。
2. 迁移治理参数：限流阈值、熔断开关、agent 启停、模型路由、超时重试、并发上限、特性开关。
3. 运行时封装：`ConfigCenter` 抽象，启动加载 + 长轮询监听变更 + 本地持久化快照兜底（决策 5）。
4. 本地 PyCharm 调试环境：支持 `NACOS_ENABLED=false` 直读本地默认值，保证三环境都能跑。
5. 提供本地默认值文件作为 fallback（Git 提交）。

**验证**：
- Nacos 正常时参数热生效；Nacos 关闭后 engine 用快照/默认值仍可用。
- 现有 `make eval-all` 结果不变；现有功能不回退。

**不做**：不碰 prompt/skill、不碰 CI、不动 Langfuse。

**退出标准**：治理参数全部经 Nacos 热生效，降级可用，单测覆盖。

---

### 阶段二：版本 ID 关联 + Prompt/Skill 内容走 Langfuse（零运行时风险先行）

**目标**：在不改变「prompt 内容权威源」的前提下，先打通 trace 与版本的归因关联；再让运行时从 Langfuse 拉 prompt（带缓存 + fallback）。

**子阶段 2a：版本 ID 关联（几乎零成本）**
1. 在 `run_attributes_context` 调用处，把当前 run 实际使用的 prompt 版本号（取自代码/DB 当前生效版本）写入 trace metadata。
2. Skill 版本同理写入 metadata。
3. 验证：Langfuse UI 可按 `prompt_version` 筛选 trace/score；评测基线可跨版本对比。
4. 此时 prompt 内容仍来自本地代码/DB，仅打版本标签，**零运行时风险**。

**子阶段 2b：运行时从 Langfuse 拉 Prompt 内容（受控引入）**
1. 启用 Langfuse SDK 客户端缓存：配置 `LANGFUSE_PROMPT_CACHE_DEFAULT_TTL_SECONDS`，启动预取（pre-fetch）。
2. 实现 `PromptProvider` 抽象：优先从 Langfuse（label=production）拉取 → 缓存 → fallback 到部署产物内嵌的 Git 兜底 prompt（决策 5）。
3. run 启动时 pin 版本（决策 2），全程不重拉。
4. Langfuse 侧：`sync.py` 继续把 Git 版本推到 Langfuse（权威源仍是 Git，决策 4）。
5. 治理参数仍走 Nacos（阶段一已就位），production 指针可暂存 Nacos 或直接用 Langfuse label（二选一，建议先直接用 Langfuse label 简化，指针同步到 Nacos 留作后续）。

**验证**：
- Langfuse 正常时按 production label 取最新版本；改 label 后新 run 用新版本（需经门禁，见阶段三）。
- Langfuse 关闭时用缓存/兜底，业务不中断。
- 现有评测结果与基线一致（同口径）。

**不做**：不做 Skill 可执行代码热加载（决策 3 永久禁止）；不接 CI 门禁。

**退出标准**：trace 含版本 metadata；运行时 prompt 经 Langfuse + 缓存 + fallback 可用；降级测试通过。

---

### 阶段三：CI 门禁面（Prompt/Skill 变更 → 离线评测 → 移动 production label）

**目标**：把 prompt/skill 版本发布纳入 CI 门禁闭环，门禁不通过不许移动 `production` label。

**范围**：
1. 建立 CI 流水线（项目当前无 `.github/workflows/`，需新建；或用项目现有的等价 CI 机制）。
2. 复用 `eval/scripts/run_experiment.py` 四层防护：L1 硬门禁 → L2 judge → L3 → 本地阈值决策 → exit code。
3. 门禁对象细化：受本次变更影响的 dataset（而非全量），按 prompt 名关联。
4. 门禁通过 → CI 调 Langfuse API 移动 `production` label（决策 1，唯一通道）→ 回写版本号到 Git 归档。
5. 加 `sync.py diff` 三端漂移检查（Git / Nacos / Langfuse），CI 阻断非预期漂移。
6. Protected Labels 核实与启用（决策 1）。

**验证**：
- 构造一个使门禁失败的 prompt 变更 → CI 阻断，label 不移动。
- 构造一个通过的变更 → label 移动，新 run 生效，trace 版本号更新。
- 人工在 UI 移动 label（若 Protected Labels 不可用）→ 漂移检查告警。

**不做**：不改门禁评分口径（沿用现有 `gate_config.yaml`）；不引入新评测维度。

**退出标准**：prompt/skill 发布全链路经 CI 门禁；label 移动唯一通道生效；漂移检查就位。

---

## 6. 风险与待评估项

| # | 风险 | 缓解 | 状态 |
|---|------|------|------|
| R1 | Protected Labels 免费版不可用 → 门禁强制力降级 | CI 独占凭证 + 漂移检查告警；必要时评估 Enterprise 版 | 待核实（决策 1） |
| R2 | SDK 缓存 TTL 与 label 切换的时序 | run 启动 pin 版本（决策 2）；缓存 miss 时取最新 label | 已决策 |
| R3 | 双依赖同时挂的冷启动可用性 | Git 兜底 prompt + 默认治理参数 fail-open（决策 5） | 已决策 |
| R4 | Skill 声明与代码不一致（声明热更了，代码没发版） | Skill 声明版本与代码版本强绑定校验，CI 检查一致性 | 待设计 |
| R5 | Nacos 运维成本（集群、三环境） | 起步单节点 + 快照；生产再扩集群；本地调试可 `NACOS_ENABLED=false` | 待评估 |
| R6 | 现有 `sync.py` 单向权威与 CI 移 label 的衔接 | 保持 Git 权威（决策 4），`sync.py` 扩展 diff 覆盖 Nacos/Langfuse label | 待设计 |
| R7 | 编排定义是否纳入热治理 | 本方案首阶段不纳入，留作后续评估（涉及 LangGraph 图热加载，复杂度高） | 暂不做 |

---

## 7. 与现有资产的对齐（不推翻、增量收敛）

| 现有资产 | 本方案下的定位变化 | 是否改动 |
|---------|-------------------|---------|
| `eval/scripts/sync.py`（Git→Langfuse 单向同步） | 保持，扩展 `diff` 覆盖 Nacos 指针与 Langfuse label 漂移 | 增量扩展 |
| `eval/scripts/sync_skills_to_langfuse.py` | 保持，作为 skill 声明版本注册器 | 不动 |
| `eval/scripts/run_experiment.py`（四层门禁） | 复用为 CI 门禁核心，接入 CI 触发 | 增量接入 |
| `evaluation/langfuse_client.py::run_attributes_context` | 复用，写入版本 metadata | 增量扩展 |
| `prompt_registry.py` / DB `agent_prompts_v20` | 降级为 fallback 兜底源 + 权威编辑源 | 运行时读取路径迁移，内容不删 |
| `agents/skills/**/skill.yaml` + Python 入口 | 保持为 Skill 权威源；Python 入口不热加载（决策 3） | 不动 |
| Langfuse ClickHouse `default.traces` 视图等 | 保持，评测基线数据面不变 | 不动 |

---

## 8. 评估检查清单（供后续方案评审用）

- [ ] 决策 1：Protected Labels 可用性已核实，label 移动唯一通道已明确
- [ ] 决策 2：run 启动 pin 版本机制已设计并验证
- [ ] 决策 3：Skill 可执行代码热加载被永久禁止，有校验
- [ ] 决策 4：权威源单一路径（Git）已确认，无双权威
- [ ] 决策 5：双依赖 fail-open 降级已实现并有测试
- [ ] 阶段一：Nacos 治理参数热生效 + 降级可用
- [ ] 阶段二：trace 含版本 metadata；运行时经 Langfuse 缓存+fallback
- [ ] 阶段三：CI 门禁阻断失败变更；label 移动唯一通道；漂移检查
- [ ] 三环境（生产/开发/本地 PyCharm）均可运行
- [ ] 现有 `make eval-all` 与功能不回退
- [ ] 相关技术文档（`docs/EVALUATION.md` 等）已同步更新