# 编排架构 — 双态编排（Dual-State Orchestration）

> AgentPortCore 的编排内核重构为**双态编排架构**：外层是一条固定的 Workflow 主骨架（6 节点，确定态），内核是 `build_plan_tiered` 四级阶梯规划（缓存 → 模板 → 自主 → 保底），在「静态确定态」与「动态自主态」之间按需切换。确定态走固定模板复用历史最优解（低延迟、可预测、可审计），动态态放权给多 Agent 自主规划（处理开放/复杂/未见过的任务），两者由阶梯规划自动裁决，业务层无感知。

## 文档位置

- 本文件：`docs/ORCHESTRATION.md` — 编排架构完整技术文档
- 顶层导航：[README.md](../README.md) · [ARCHITECTURE.md](./ARCHITECTURE.md)

---

## 1. 为什么是「双态」

| 维度 | 静态确定态 | 动态自主态 |
|------|-----------|-----------|
| 触发 | 任务有历史最优解 / 匹配固定模板 | 任务开放、复杂、未见过，模板不适用 |
| 规划来源 | PlanMemory 缓存 or 固定 DAG 模板 | Swarm 多 Agent 自主规划 |
| 延迟 | 低（复用） | 较高（实时规划） |
| 可预测性 | 高（行为确定、可审计、可回放） | 中（每次规划可能不同） |
| 成本 | 低 | 高 |
| 兜底 | — | 不可用时降级为强制模板（tier4） |

**核心设计原则**：优先确定态（缓存/模板），只有当确定态不适用时才放权给动态态，动态态失败再兜底回确定态 —— 保证「规划永不失败」，同时最大化复用与可预测性。

---

## 2. 总体架构

```
┌──────────────────────────────────────────────────────────────────────────┐
│                  外层：Workflow 主骨架（6 节点，固定）                     │
│   trigger → plan → security_gate → approval → execute → closure          │
│   （main_skeleton_runner.py，全任务类型统一收口）                          │
└──────────────────────────────────┬───────────────────────────────────────┘
                                   │ plan 节点调用
                                   ▼
┌──────────────────────────────────────────────────────────────────────────┐
│               内核：build_plan_tiered 四级阶梯规划                         │
│                                                                            │
│   ┌─ tier1  PlanMemory 缓存命中 ──────────────────────┐ 确定态            │
│   │  历史 DagPlan 向量检索 + 复杂度匹配 → 直接复用      │                   │
│   └───────────────────┬────────────────────────────────┘                   │
│              未命中     ▼                                                   │
│   ┌─ tier2  固定 DAG 模板（模板优先，与 tier3 同级二选一）┐ 确定态          │
│   │  按复杂度/Agent 配置匹配预制模板                      │                   │
│   └───────────────────┬────────────────────────────────┘                   │
│              不适用     ▼                                                   │
│   ┌─ tier3  Swarm 多 Agent 自主规划 ────────────────┐ 动态态          │
│   │  StateGraph(SwarmState) 多 Agent 自主 route + 协商   │                   │
│   └───────────────────┬────────────────────────────────┘                   │
│              不可用     ▼                                                   │
│   ┌─ tier4  强制固定模板（保底，规划永不失败）───────────┐ 确定态          │
│   │  记录 compile_warnings，保证始终产出可执行 plan        │                   │
│   └────────────────────────────────────────────────────┘                   │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## 3. 外层 Workflow 主骨架（6 节点）

`application/use_cases/main_skeleton_runner.py` 定义固定六节点顺序，所有任务类型（simple_agent / simple_chat / full_orchestration / ...）统一走该骨架，由 `plan_type` 决定各节点内部行为。

```
skeleton_order = [
  "trigger",       # 触发与初始化（状态装载、flow_id 绑定；四层安全门禁由外层 verify_four_layer_gate 完成，此处占位不重复）
  "plan",          # 澄清(可选) → 模型路由(model_router) → build_plan_tiered 阶梯规划
  "security_gate", # 四层安全闸门（输入/输出/工具/数据，orchestrator/security_gate.py）
  "approval",      # 人工审批 HITL（高风险动作暂停，等待 approve/reject）
  "execute",       # 执行 plan：DAG wave 并行 or Swarm 动态 or 单 Agent 串行
  "closure",       # 记忆固化、归档、终态事件（flow_*）、清理
]
```

### 节点职责

| 节点 | 职责 | 可短路返回 |
|------|------|-----------|
| trigger | 状态初始化、绑定 flow_id、装载 plan_data | — |
| plan | 可选澄清对话 → ModelRouter 选模型 → 阶梯规划产出 `dag_plan` + `plan_source` | `too_vague`（澄清后仍模糊） |
| security_gate | 四层安全闸门拦截（输入越权/注入/危险工具/敏感数据） | 拦截即终止 |
| approval | 高风险动作需人工审批（HITL） | `approval_rejected` / `cancel_before_exec` |
| execute | 按 plan_source 分流执行 | — |
| closure | 记忆巩固（`consolidate_after_run`）、PlanMemory 写入、终态事件 | — |

短路返回统一抛 `SkeletonShortCircuit`，由 runner 捕获并转为正常终态（不记为异常）。

---

## 4. 内核：四级阶梯规划（build_plan_tiered）

`application/use_cases/dag_plan.py::build_plan_tiered`，输入 `complexity_level` / `sub_agents` / `plan_type` 等，输出 `(plan, source, compile_warnings)`，`source ∈ {plan_memory, fixed_template, swarm}`。

### tier1 — PlanMemory 缓存命中（确定态）

历史执行过的 DagPlan 经去重、质量评分后存入 PlanMemory（`domain/dynamic/services/plan_memory.py`，pgvector 优先 / 内存降级双后端）。新任务先做向量检索：若命中**相似且复杂度匹配**的历史计划，直接复用（可选 refinement）。

- 配置：`plan_memory_match_enabled`（默认 true）
- 命中 → `source = "plan_memory"`，跳过后续 tier

### tier2 — 固定 DAG 模板（确定态，与 tier3 同级二选一，模板优先）

`_fixed_template_applicable(complexity_level, sub_agents, complexity_confidence, ...)` 判断是否适用预制模板（如 L2 simple_plan、L3 full_plan 的标准 wave 结构）。退化（无可用 distinct sub_agents）或复杂度置信度低于 `fixed_template_min_confidence`（默认 0.65，边界模糊）时不适用，下放 tier3 Swarm；适用则按模板编译 DagPlan。

- 配置：`fixed_template_enabled`（默认 true）、`fixed_template_min_confidence`（默认 0.65，置信度低于此值视为边界模糊 → 下放 tier3 Swarm，扩大放权触发面）
- 命中 → `source = "fixed_template"`
- **不适用则不降级到保底，而是下放给 tier3 Swarm**（避免复杂任务被强行套模板退化为单 Agent 串行，失去确定性复用价值）

### tier3 — Swarm 多 Agent 自主规划（动态态）

模板不适用时，`source` 保持 `None`，执行层按 `source = "swarm"` 分流到 `SwarmAgent`：基于 LangGraph `StateGraph(SwarmState)` 的多 Agent 自主规划，Agent 间通过黑板（`tiered_blackboard.py`）共享中间结果、自主 route 与协商。

- 前置：`_swarm_available()`（`mode != off`）
- Swarm 模式：`off`（禁用）/ `on`（全量，双态编排主路径，默认）/ `canary`（按百分比灰度）/ `shadow`（双轨 diff，不接管主路径）；canary/shadow 需同时开启 `swarm_gray_enabled`（默认 false），否则回退为 on

### tier4 — 强制固定模板（保底，确定态）

当 PlanMemory、固定模板、Swarm 三者均不可用时，强制使用 fixed_template，并在 `compile_warnings` 记录 `"all planning tiers unavailable, forced fixed template fallback"`，保证**规划永不失败**。

```
规划产出不变量：
  任意 tier 产出的 plan 都可被 execute 节点消费
  source ∈ {plan_memory, fixed_template, swarm} 三选一
  tier4 是最终兜底，绝不会向上返回 None
```

---

## 5. 执行层分流

`execute` 节点按 `plan_source` 分流：

| plan_source | 执行器 | 说明 |
|-------------|--------|------|
| `plan_memory` / `fixed_template` | `DagExecutor`（`application/dag_executor.py`） | Kahn 拓扑排序 → wave 并行（`Command(goto=list[Send])` 派发），wave 间严格依赖 |
| `swarm` | `SwarmAgent` | 多 Agent 自主规划 + 黑板协作，运行时动态决定子任务 |
| 单 Agent / chat | `ChatbotAgent` / `create_react_agent` | 不走 DAG，单 Agent 串行 |

中断恢复：LangGraph `AsyncPostgresSaver` checkpoint 持久化，`UnifiedReconciler` 扫描 Lease 过期 / checkpoint 中断 / 队列卡壳三类异常并恢复。

---

## 6. 状态机：Run 全生命周期

Run 状态机覆盖主骨架六个阶段的流转与异常分支：

```
                ┌──────────┐
                │  queued  │  (CAS Lease 抢占)
                └────┬─────┘
                     ▼
                ┌──────────┐
                │ running  │ ── trigger ──┐
                └────┬─────┘              │
            ┌────────┼─────────┐          │
            ▼        ▼         ▼          │
      clarifying  planning  executing     │
            │        │         │          │
            │        │    ┌────┴────┐     │
            │        │    ▼         ▼     │
            │        │  (wave 并行)(swarm)│
            │        │         │          │
            │   security_gate  │          │
            │        │    approval (HITL) │
            ▼        ▼         ▼          │
        ┌──────────────────────────┐      │
        │     closure → 终态        │◄─────┘
        └──────┬────────┬──────────┘
               ▼        ▼
          completed   failed
               │        │
               │     canceling → cancelled
               │
          retrying (可重试) → queued
```

事件通过 PG LISTEN/NOTIFY 实时广播，前端经 AG-UI 事件流消费。

---

## 7. 关键开关

| 配置 | 作用 |
|------|------|
| `plan_memory_match_enabled` | tier1 PlanMemory 缓存匹配开关 |
| `fixed_template_enabled` | tier2 固定模板开关 |
| `swarm_*` 相关 | tier3 Swarm 模式（off/shadow/auto）、Agent 配置 |
| `security_gate_*` | 四层安全闸门各层开关 |
| `hitl_*` | 人工审批（approval 节点）开关与阈值 |

---

## 8. 架构树形图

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