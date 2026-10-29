# 多 Agent 编排升级方案：LangGraph 骨架 ↔ DAG 引擎 全链路打通

> 定位：在 AgentPortCore 已实现的"骨架-实例-Run 三层 + DagPlan/DagExec 两层嵌套"架构基础上，打通 **MetaRouter → DagPlan** 入口通道，补齐骨架声明兼容级、对齐 2026 业界主流协作模式（Agent-as-Tools / Handoffs / Group Chat），最终输出一套 **可独立用于项目升级、多次查漏补缺** 的完整技术方案。
>
> 范围：现状盘点、问题根因、2026 主流框架交叉对比、最优设计方案、分阶段落地（Phase 0-5，精确到文件/行号）、验证清单、风险与注意事项。
>
> 依赖：本方案的前置工作已在 `agent-instance-selection-integration.md` 中完成（实例下拉框改造、Run 新增 instance_id 列、`_resolve_instance_context()` 实例合并链）。
>
> 状态：✅ 方案已定稿，Phase 0 可立即实施。

---

## 一、现状盘点（精确到代码行号）

### 1.1 骨架声明层

| 组件 | 文件 | 状态 | 说明 |
|---|---|---|---|
| `is_subagent_capable` | `domain/entities/agent.py:77` | ✅ 已实现 | 默认 `True`，AgentManifest 声明能否被子骨架调用 |
| `max_subagent_depth` | `domain/entities/agent.py:78` | ✅ 已实现 | 递归深度保护 |
| `supported_plan_levels` | — | ❌ 缺失 | 骨架未声明自己能被 meta_router 用在哪些 plan 里 |
| `can_orchestrate` | — | ❌ 缺失 | 骨架未声明自己能否做 L3/L4 的 primary（需要 planner 能力） |

### 1.2 MetaRouter 层

| 组件 | 文件 | 状态 | 说明 |
|---|---|---|---|
| `RouteDecision` 7 字段 | `agents/router.py:11-18` | ✅ 全部已实现 | `primary_agent` / `plan` / `complexity_level` / `sub_agents` / `need_verify` / `confidence` / `strategy` |
| 复杂度估算 `_estimate_complexity_v2` | `agents/router.py:137+` | ✅ 已实现 | L1-L4 四级分层 |
| Plan 决策分发 | `agents/router.py:73-135` | ✅ 已实现 | L1→direct, L2→sequential, L3→plan_execute, L4→full_orchestration |
| 骨架兼容性过滤 | — | ❌ 缺失 | 未根据 `supported_plan_levels` / `can_orchestrate` 过滤候选骨架 |

### 1.3 Run 创建链路

| 组件 | 文件 | 状态 | 说明 |
|---|---|---|---|
| `Run.plan_type` 列 | `models.py:107` | ✅ 已实现 | `Column(String(32), nullable=True)` |
| `Run.plan_data` 列 | `models.py:108` | ✅ 已实现 | `Column(JSONB, default=dict, nullable=False)` |
| `run_service.create_chat_run` 签名 | `run_service.py:138-139` | ✅ 已实现 | 已有 `plan_type: str \| None` 和 `plan_data: dict \| None` 参数 |
| MetaRouter → run_service 传递 | `server/routers/core.py:302-327` | ❌ **核心缺口** | 只传 `decision.primary_agent` 给 `agent_slug_for_service`，`plan_type=req.plan_type`（用户手动传的），不是 `decision.plan` |

**core.py 当前实际代码（问题所在）：**

```python
# core.py 约第 302-327 行
decision = await meta_router.route(text_for_router, agent_list)
agent_slug_for_service = decision.primary_agent   # ✅ 用了

# ❌ 以下字段全被丢弃:
# decision.plan            (应传给 run_service.plan_type)
# decision.complexity_level (应写入 run_service.plan_data)
# decision.sub_agents       (应写入 run_service.plan_data)
# decision.need_verify      (应写入 run_service.plan_data)
# decision.confidence       (应写入 run_service.plan_data)
# decision.strategy         (应写入 run_service.plan_data)

result = await run_service.create_chat_run(
    uid=uid,
    agent_slug=agent_slug_for_service,
    plan_type=req.plan_type,     # ❌ 用的是用户手动传的！
    plan_data=req.plan_data,     # ❌ 同上，不是 meta_router 来的
    ...
)
```

### 1.4 DAG 引擎层

| 组件 | 文件 | 状态 | 说明 |
|---|---|---|---|
| `DagPlan` / `DagNode` 实体 | `domain/entities/dag.py` | ✅ 已实现 | `DagNode` 含 `agent_slug` / `depends_on` / `condition_expr` / `branches` / `verify_by` / `input_mapping` |
| `dag_plan_builder` | `domain/dynamic/services/dag_plan_builder.py` | ✅ 已实现 | 根据 complexity/plan/sub_agents 构建 DagPlan |
| `dag_plan_builder_v2` | `domain/dynamic/services/dag_plan_builder_v2.py` | ✅ 已实现 | V2 版，支持 waves 和 verify 节点 |
| `dag_exec` | `application/use_cases/dag_exec.py` | ✅ 已实现 | `execute_dag_with_replan` 带失败重规划 |
| `dag_exec_v2` | `domain/dynamic/services/dag_exec_v2.py` | ✅ 已实现 | V2 版 |
| `replanner` | `domain/dynamic/services/replanner.py` | ✅ 已实现 | LLM 驱动的失败重规划 |
| `conditional_expr_engine` | `domain/dynamic/services/conditional_expr_engine.py` | ✅ 已实现 | DagNode 级条件分支表达式引擎 |
| `dag_persistence` | `infrastructure/postgres/dag_persistence.py` | ✅ 已实现 | DagNode 级状态持久化 |
| `run_executor._execute_dag_plan` | `application/use_cases/run_executor.py` | ✅ 已实现 | DAG 引擎入口，内部调用 `run_dag_node` |
| `run_dag_node` | 同上 | ✅ 已实现 | 每个 DagNode 内部走"单骨架直跑"路径（递归调用骨架 LangGraph） |

### 1.5 缺口总结（精确计数）

```
❌ Phase 0 必须补的 (约 80 行):
├─ core.py: RouteDecision.plan → run_service.plan_type 传递
├─ core.py: RouteDecision.complexity_level/sub_agents/need_verify/confidence/strategy → run_service.plan_data 灌入
├─ domain/entities/agent.py: 新增 supported_plan_levels / can_orchestrate 类属性
├─ agents/router.py: route() 加骨架兼容性过滤逻辑
└─ agents/registry.py: 注册时收集骨架的 supported_plan_levels / can_orchestrate 到 agent_list

❌ Phase 1-5 待补的 (见后续章节):
├─ Agent-as-Tools 模式 (骨架当工具调用)
├─ Handoffs 模式 (对话所有权转移)
├─ Group Chat 模式 (多骨架共享对话历史)
├─ A2A 协议对齐 (Agent-to-Agent 互操作)
├─ 第一批专业骨架 (DeepResearcherAgent / LegalReviewerAgent / RiskAssessorAgent / CriticAgent)
└─ Forked Subagents 能力
```

---

## 二、核心概念澄清：两层图、三层骨架-实例-Run

### 2.1 两层图的数学本质

| 维度 | LangGraph StateGraph（骨架内部） | DagPlan（引擎层 DAG 编排） |
|---|---|---|
| **数学结构** | 有向图（允许环） | 严格有向无环图（DAG，topological sort） |
| **节点是什么** | LLM 调用 / 工具调用 / Python 函数 | 一整个骨架调用（内部又跑 LangGraph） |
| **节点内部复杂度** | 一次 LLM 推理 或 一次工具调用 | 可能包含 agent↔tools 循环的完整执行 |
| **循环能力** | ✅ 核心能力（ReAct 的 model↔tools 循环；planner→reflect→replan 循环） | ❌ 禁止。用 topological sort 排 waves，检测到环会 force-break |
| **并行能力** | ❌ 单 StateGraph 内部节点串行 | ✅ 同一 wave 内多个 DagNode asyncio.gather 并行 |
| **谁定义图** | **骨架自己** 的 `_build_graph()` 硬编码 | **引擎层** `dag_plan_builder_v2` 根据 meta_router 决策动态拼 |
| **状态共享** | 所有节点共享同一个 `State` 对象（MessagesState） | 节点间输入输出隔离，通过 `input_mapping` 映射传递 |
| **失败处理** | LangGraph 内置 checkpoint + retry | 引擎层 `replanner` + `cancel_checker` + priority queue |
| **持久化粒度** | LangGraph checkpoint（State 整体快照） | DagNode 级 status 持久化（dag_persistence） |
| **可观测粒度** | LangSmith trace step | DagNode 级 SSE 事件 + step_tracer 独立 step |
| **代码位置** | `agents/chatbot/graph.py:_build_graph()` | `domain/dynamic/services/dag_plan_builder_v2.py` + `application/use_cases/dag_exec.py` |

### 2.2 三层骨架-实例-Run

```
骨架 Manifest (AgentManifest)
├─ 定义: _build_graph() + capabilities + default_config + supported_plan_levels + can_orchestrate
├─ 物理: Python 类 + agent_manifests 表
├─ 生命周期: 静态注册，升级时重新部署
├─ 示例: ChatbotAgent 声明 supported_plan_levels=("direct",), can_orchestrate=False
│
实例 Instance (AgentConfigInstance)
├─ 定义: manifest_slug + config_overrides + share_policy + is_default
├─ 物理: agent_config_instances 表
├─ 生命周期: admin-console 动态创建/销毁
├─ 核心价值: 给骨架灌料（温度、system_prompt、工具白名单、知识库范围）
├─ 合并链: BaseContext defaults → Manifest.default_config → Instance.config_overrides → 运行时覆盖
│
运行 Run (AgentRun)
├─ 定义: agent_slug + instance_id + plan_type + plan_data + input_payload + status
├─ 物理: agent_runs 表
├─ 生命周期: 每次用户发消息创建，有状态机 (pending→running→completed/failed/cancelled)
├─ 核心价值: 完整追溯一次执行（用了哪个骨架、哪个实例、什么 plan、哪些 DagNode）
```

### 2.3 两层图 × 三层模型 的嵌套关系

```
Run 创建
│
├─ meta_router.route() → RouteDecision {plan, complexity, primary_agent, sub_agents, ...}
│
├─ run_service.create_chat_run(
│     agent_slug=primary_agent,
│     instance_id=...,
│     plan_type=decision.plan,              ← 从 meta_router 来
│     plan_data={                           ← 从 meta_router 来
│         complexity_level, sub_agents, need_verify, confidence, strategy
│     }
│ )
│
├─ agent_runs 落库
│   { agent_slug, instance_id, plan_type, plan_data, input_payload }
│
└─ run_executor.execute_run()
    │
    ├─ if plan_type ∈ {sequential, plan_execute, full_orchestration}:
    │   └─ _execute_dag_plan() → DagPlan → DagNode 级并行/串行
    │       └─ 每个 DagNode 内部:
    │           agent = agent_registry.get(DagNode.agent_slug)
    │           graph = agent.get_graph(merged_context)    ← LangGraph StateGraph
    │           graph.invoke(messages)                       ← LangGraph 内部执行
    │
    └─ elif plan_type in {"direct", None}:
        └─ 跳过 DAG 引擎，单骨架直跑
            agent = agent_registry.get(agent_slug)
            graph = agent.get_graph(merged_context)
            graph.invoke(messages)
```

---

## 三、2026 主流多 Agent 框架交叉对比评估

### 3.1 对比维度定义

| # | 维度 | 说明 |
|---|---|---|
| D1 | 编排模型 | 多 Agent 之间怎么协作（supervisor/handoff/graph/group chat/swarm） |
| D2 | 图的表达能力 | 能否表达显式 DAG + 条件分支 + 循环 + 并行 |
| D3 | 骨架-实例分离 | 能否同骨架多实例（配置不同但结构相同） |
| D4 | 并行执行 | 原生并行能力（同一 wave 多 agent 同时跑） |
| D5 | 持久化/Durable | 节点级状态持久化 + 失败恢复 + replan |
| D6 | 可观测性 | 节点级 trace + metrics + 审计 |

### 3.2 七框架 × 六维度 对比矩阵

| 维度 | LangGraph | DeepAgents | CrewAI | OpenAI Agents SDK | Microsoft Agent Framework | Google ADK | Pydantic AI | **AgentPortCore** |
|---|---|---|---|---|---|---|---|---|
| **D1 编排模型** | StateGraph 显式图 + supervisor | Subagents + write_todos harness | Agent/Task/Process | Handoffs + Agents-as-Tools | Group Chat + Handoff + Mesh | Coordinator/Dispatcher + Parallel | Dynamic workflows + subagents | DagPlan waves + LangGraph 嵌套 + 5 种 plan 模式 |
| **D2 图表达** | ✅ 条件边/循环/Send() 并行 | ⚠️ harness 层能力，内部 LangGraph | ❌ Sequential 或 Hierarchical | ❌ Handoffs 是链 | ⚠️ Group Chat 隐式星形 | ⚠️ Hierarchy tree | ✅ Dynamic workflow graph | ✅ DagPlan nodes + waves + condition_expr + branches + verify_by |
| **D3 骨架-实例** | ❌ 无此概念 | ❌ subagents dict 无类型化 | ❌ Agent/Task 分离但无多实例 | ❌ Agent 即实例 | ❌ Agent 即实例 | ❌ 无此概念 | ❌ Agent 即实例 | ✅ BaseAgent + AgentConfigInstance + AgentRun 三层独立实体 + ACL 四级共享 |
| **D4 并行** | ⚠️ Send() 派发粒度粗 | ✅ Async subagents | ✅ Process.parallel | ❌ 串行 | ✅ Group Chat orchestrator | ✅ ParallelAgent | ✅ swarm 并行 | ✅ DagPlan.waves + asyncio.gather 原生并行 |
| **D5 持久化** | ✅ Checkpointer 内置 | ✅ 继承 LangGraph checkpoint | ❌ 无内置 | ❌ 无内置 | ✅ Group Chat durable session | ✅ Session 持久化 | ✅ DBOSAgent 持久化 | ✅ DagNode 级 dag_persistence + lease_manager + Run 状态机 |
| **D6 可观测** | ✅ LangSmith | ✅ LangSmith | ⚠️ 内部 traces | ❌ 无内置 | ✅ Microsoft Monitor | ✅ ADK telemetry | ✅ Pydantic AI traces | ✅ step_tracer + otel_middleware + metrics + SSE dag_plan 事件 |

### 3.3 五种协作模式 × 本项目支持度

2026 业界归纳的五种主流多 Agent 协作模式：

| 模式 | 核心思想 | 代表框架 | 图结构 | 动态性 | 本项目支持度 |
|---|---|---|---|---|---|
| **① Supervisor/Orchestrator-Worker** | LLM 中心协调者决定派任务给谁、收集结果、写最终答案 | LangGraph supervisor, DeepAgents, Claude Agent SDK, Microsoft Agent Framework Magentic | 星形 | 高 | ✅ `plan="full_orchestration"` 时 primary 骨架就是 Supervisor |
| **② Handoffs** | Triage Agent 把对话 handoff 给 Specialist Agent，Specialist 接管对话，完成后返回控制权 | OpenAI Agents SDK, Microsoft Agent Framework | 链式，支持条件 handoff | 高 | ⚠️ `create_subagent_run` 函数已存在，但无"对话所有权转移"语义 |
| **③ Graph/DAG 显式编排** | 开发者或引擎动态定义节点+边+条件分支，引擎按图执行 | LangGraph StateGraph, Pydantic AI Dynamic Workflows, Apache Airflow | 任意 DAG | 低（预定义） / 高（动态拼） | ✅ `dag_plan_builder_v2` 动态拼 + `conditional_expr_engine` 条件分支 |
| **④ Group Chat** | 多 Agent 在群聊里，Orchestrator（LLM 或规则）选谁说话，agent 互看完整对话历史 | Microsoft Agent Framework, Semantic Kernel | 完全图 | 最高 | ❌ DagNode 间输入输出隔离，无共享对话历史 |
| **⑤ Swarm 去中心化** | 无中心协调者，每个 agent 自主决定要不要继续、要不要请求 peers | AutoGen 原版, Microsoft Agent Framework Swarm, Pydantic AI Swarm | 完全图，无中心 | 最高 | ❌ meta_router 是单点路由，无去中心化能力 |

### 3.4 本项目架构 vs 业界最优方案评估

```
已验证优于业界的维度:
├─ ✅ 骨架-实例-Run 三层物理分离 + ACL 四级共享 → 业内无对标实现
├─ ✅ DagPlan 动态拼 DAG (meta_router 决策 → dag_plan_builder_v2 执行) → LangGraph/Pydantic AI 有类似能力但未结合 ACL
├─ ✅ DagNode 级 replan + verify + condition_expr → 比 LangGraph Send() 粒度更细
├─ ✅ 两层嵌套 (LangGraph 内部 + DagPlan 外部) → LangGraph 的 Send() 无法实现同 wave 并行 + 等待全部完成再 merge
├─ ✅ Run.plan_type / Run.plan_data 持久化 → CrewAI/OpenAI SDK 无此能力

弱于业界的维度:
├─ ❌ Supervisor-Worker: DagPlan 实现了编排，但 supervisor 的 LLM 动态路由质量依赖 meta_router 决策
├─ ❌ Handoffs: create_subagent_run 已存在但无对话所有权转移
├─ ❌ Group Chat: DagNode 间输入输出隔离，无共享对话历史
├─ ❌ Agent-as-Tools: 骨架声明自己是其他骨架的 tool 调用 — DeepAgents/Pydantic AI 已实现
├─ ❌ A2A 协议: Google 2026 标准，Agent-to-Agent 互操作 — 完全缺失
├─ ❌ Forked Subagents: DeepAgents 2026 新能力，子 agent 继承 supervisor 上下文 — 缺失

综合评价: 架构设计水平 > 80% 主流框架，骨架-实例分离 + DagPlan 动态拼 + LangGraph 嵌套 = 独特优势
```

---

## 四、最优设计方案

### 4.1 设计铁律（来自 `fused-optimal-agent-architecture.md`）

| # | 原则 | 说明 |
|---|---|---|
| P1 | 骨架-实例-Run 三层物理分离 | 各自有独立持久化、独立版本、独立生命周期 |
| P2 | 骨架必须声明式表达 | `capabilities` / `default_config` / `supported_plan_levels` / `can_orchestrate` |
| P3 | 实例化是多层 merge 链 | BaseContext defaults → Manifest.default_config → Instance.config_overrides → 运行时覆盖 |
| P4 | DAG 是引擎层能力，不是骨架层能力 | 骨架只管自己的 LangGraph 内部节点图；DagPlan 动态拼骨架协作图 |
| P5 | 并发隔离粒度可按模式配置 | ISOLATED（独立 thread/sandbox）/ COLLABORATIVE（共享 blackboard）/ FEDERATED（跨引擎） |
| P6 | 治理安全内嵌到实体 | `blocked_tools` / `thread_busy` 409 语义 / `created_by_run_id` 执行树追溯 |
| P7 | Plan/Dag 是强类型实体 | 可持久化、可恢复、可结构化查询、可 replan |
| P8 | 动态逻辑在动态核心域 Layer 1 | 调度/协作/replan 是核心业务规则，不是上层编排逻辑 |

### 4.2 四层架构总览

```
═══════════════════════════════════════════════════════════════════════
 Layer 0: 骨架声明层 (静态，注册时确定)
═══════════════════════════════════════════════════════════════════════
 BaseAgent / AgentManifest
 ├─ _build_graph() → LangGraph StateGraph (内部节点图 + 循环 + 条件跳转)
 ├─ supported_plan_levels: tuple[str, ...]  ← 新增：声明能被哪些 plan 用
 ├─ can_orchestrate: bool                    ← 新增：能做 L3/L4 primary（需要 planner 能力）
 ├─ is_subagent_capable: bool                ← 已存在：能被串联调用
 ├─ default_config: dict                     ← 骨架级默认灌料
 └─ capabilities: list[str]                  ← meta_router 匹配关键词

═══════════════════════════════════════════════════════════════════════
 Layer 1: 运行时决策层 (动态，每次 Run 创建时)
═══════════════════════════════════════════════════════════════════════
 MetaAgentRouter.route(user_query, available_agents)
 ├─ ① keyword + embedding + hybrid 匹配 → 候选骨架列表
 ├─ ② 根据 user_query 估算复杂度 L1-L4
 ├─ ③ 根据 complexity 过滤 supported_plan_levels
 │     complexity=L3 → 排除 can_orchestrate=False 的骨架做 primary
 │     complexity=L4 → 同上 + 排除 is_subagent_capable=False 的骨架做 sub
 ├─ ④ 输出 RouteDecision(
 │       primary_agent, plan, complexity_level,
 │       sub_agents, need_verify, confidence, strategy
 │     )
 └─ 核心决策: plan_type 决定走哪条执行路径
     "direct" → 单骨架直跑，跳过 DAG 引擎
     "sequential" → DAG 引擎线性 chain
     "plan_execute" → DAG 引擎 planner→exec→synthesis
     "full_orchestration" → DAG 引擎多 wave 并行 + verify + replan

═══════════════════════════════════════════════════════════════════════
 Layer 2: 执行路径分发 (run_executor.execute_run)
═══════════════════════════════════════════════════════════════════════
 ┌───────────────────────┐  ┌─────────────────────────────────────────┐
 │ plan_type="direct"    │  │ plan_type ∈ {sequential,               │
 │ 或骨架不支持 DAG       │  │              plan_execute,             │
 └───────────┬───────────┘  │              full_orchestration}         │
             │              └──────────────┬──────────────────────────┘
             ▼                             ▼
 ┌─────────────────────────┐  ┌─────────────────────────────────────────┐
 │ 单骨架直跑               │  │ DagPlan + DagExecutor                  │
 │ agent_registry.get(slug) │  │ dag_plan_builder_v2(                  │
 │ → agent.get_graph(ctx)   │  │     plan_type, plan_data, ctx         │
 │ → graph.invoke(messages) │  │ ) → DagPlan{nodes, waves, verify}      │
 └─────────────────────────┘  │ dag_exec.execute_dag_with_replan(      │
                               │     DagPlan, run, ctx                  │
                               │ )                                      │
                               │   wave 1: run_dag_node("planner")      │
                               │     → 内部 LangGraph                   │
                               │   wave 2: asyncio.gather(              │
                               │       run_dag_node("legal"),           │
                               │       run_dag_node("risk")             │
                               │     )  ← 并行!                        │
                               │   wave 3: run_dag_node("critic")      │
                               │     → verify 交叉验证                  │
                               │   wave 4: run_dag_node("synthesis")   │
                               └─────────────────────────────────────────┘

═══════════════════════════════════════════════════════════════════════
 Layer 3: 骨架 LangGraph 内部执行 (每个 DagNode 内部递归)
═══════════════════════════════════════════════════════════════════════
 run_dag_node(DagNode("legal_review", agent_slug="LegalReviewerAgent"))
 ├─ agent = agent_registry.get("LegalReviewerAgent")
 ├─ graph = agent.get_graph(merged_context)   ← LangGraph StateGraph
 ├─ graph.invoke(messages_from_upstream)
 │   ┌──────────────────────────────────────────┐
 │   │ LegalReviewerAgent._build_graph() 内部:    │
 │   │  ┌────────┐  ┌──────────┐  ┌────────┐   │
 │   │  │ 加载    │→│ kb_search │→│ 比对标记 │→│ 生成报告 │   │
 │   │  └────────┘  └──────────┘  └────────┘  └────────┘   │
 │   └──────────────────────────────────────────┘
 └─ 输出: 法务合规审查子报告 → 传给下游 DagNode via input_mapping
```

### 4.3 五种 Plan 模式 × DagPlan 结构 映射表

| plan_type | complexity | DagPlan 结构 | DagNode.agent_slug 来源 | 骨架内部 LangGraph |
|---|---|---|---|---|
| `"direct"` | L1 | **跳过 DAG**，单骨架直跑 | `RouteDecision.primary_agent` | 骨架自己决定（ReAct / 线性 / Planner-Reflect...） |
| `"sequential"` | L2 | 线性 chain，单 wave 单节点 | primary → sub_agents[0] → sub_agents[1] → ... | 同上，每个节点内部又是"单骨架直跑" |
| `"plan_execute"` | L3 | planner → [exec_nodes] → synthesis | primary(planner) + sub_agents(exec) + primary(synthesis) | primary 必须声明 `can_orchestrate=True`（有 planner 能力） |
| `"full_orchestration"` | L4 | 多 wave + verify + replan | primary + sub_agents 全部并行（同 wave）→ CriticAgent verify → primary synthesis | 不要求任何骨架 `can_orchestrate=True`，编排解耦到引擎层 |

### 4.4 骨架声明代码示例

```python
# domain/entities/agent.py — 新增 2 个类属性

class AgentManifest(BaseEntity):
    # ... 现有字段 ...
    is_subagent_capable: bool = True          # ✅ 已存在
    max_subagent_depth: int = 3               # ✅ 已存在
    
    # ★ Phase 1 新增
    supported_plan_levels: tuple[str, ...] = ("direct",)
    can_orchestrate: bool = False
```

```python
# agents/chatbot/manifest.py — 声明骨架兼容级

class ChatbotAgentManifest(AgentManifest):
    slug: str = "ChatbotAgent"
    supported_plan_levels: tuple[str, ...] = ("direct",)   # 只能单独跑，不能当 primary/sub
    can_orchestrate: bool = False
    is_subagent_capable: bool = False                      # 也不能被串联调用
    capabilities: list[str] = ["knowledge_query", "tool_use", "conversation"]
```

```python
# agents/deep_researcher/manifest.py — 待实现

class DeepResearcherAgentManifest(AgentManifest):
    slug: str = "DeepResearcherAgent"
    supported_plan_levels: tuple[str, ...] = ("direct", "sequential", "plan_execute", "full_orchestration")
    can_orchestrate: bool = True
    is_subagent_capable: bool = True
    capabilities: list[str] = ["research", "web_search", "synthesis", "kb_query", "planning"]
```

```python
# agents/legal_reviewer/manifest.py — 待实现

class LegalReviewerAgentManifest(AgentManifest):
    slug: str = "LegalReviewerAgent"
    supported_plan_levels: tuple[str, ...] = ("direct", "sequential", "full_orchestration")
    can_orchestrate: bool = False                      # 没有 planner 能力
    is_subagent_capable: bool = True                   # 能被串联/并行调用
    capabilities: list[str] = ["legal_review", "compliance_check", "contract_analysis"]
```

---

## 五、Phase 0 — 打通 MetaRouter → DagPlan 通道（当前最高优先级）

### 5.1 改动清单（精确到文件 + 行号 + 改动内容）

#### 改动 1：`domain/entities/agent.py` — 新增 2 个骨架声明属性

```
文件: src/agentportcore/engine/domain/entities/agent.py
位置: AgentManifest 类属性区域 (约第 77 行附近)

现有代码:
    is_subagent_capable: bool = True
    max_subagent_depth: int = 3

新增:
    supported_plan_levels: tuple[str, ...] = ("direct",)
    can_orchestrate: bool = False
```

#### 改动 2：`agents/router.py` — route() 加骨架兼容性过滤

```
文件: src/agentportcore/engine/agents/router.py
位置: route() 方法中，复杂度估算后、plan 决策前 (约第 78-92 行之间)

现有代码 (简化):
    complexity = self._estimate_complexity_v2(user_query)
    # ... 直接匹配 primary_agent ...
    if complexity == "L1":
        return RouteDecision(plan="direct", ...)

新增过滤逻辑:
    complexity = self._estimate_complexity_v2(user_query)
    
    # ★ 新增: 根据复杂度过滤骨架兼容性
    if available_agents:
        if complexity in ("L3", "L4"):
            # 需要能做 orchestration 的骨架当 primary
            orchestratable = [
                a for a in available_agents
                if a.get("can_orchestrate", False)
                and "plan_execute" in a.get("supported_plan_levels", ("direct",))
            ]
            if orchestratable:
                primary_candidates = orchestratable
            else:
                primary_candidates = available_agents  # fallback
        else:
            primary_candidates = available_agents
        
        # 过滤 sub_agents 候选
        subagent_candidates = [
            a for a in available_agents
            if a.get("is_subagent_capable", True)
        ]
    
    # 后续匹配逻辑改用 primary_candidates / subagent_candidates
```

#### 改动 3：`agents/registry.py` — 注册时收集骨架声明

```
文件: src/agentportcore/engine/agents/registry.py
位置: register() 方法中，骨架注册进 registry 时

现有代码 (简化):
    self._agents[manifest.slug] = instance

新增 (构建 available_agents dict 时):
    {
        "slug": manifest.slug,
        "capabilities": manifest.capabilities,
        "can_orchestrate": manifest.can_orchestrate,
        "is_subagent_capable": manifest.is_subagent_capable,
        "supported_plan_levels": manifest.supported_plan_levels,
        # ... 其他 meta 信息 ...
    }
```

#### 改动 4：`server/routers/core.py` — RouteDecision 完整传递给 run_service

```
文件: src/agentportcore/engine/server/routers/core.py
位置: create_run 端点内，meta_router.route() 之后 (约第 295-327 行)

现有代码:
    decision = await meta_router.route(text_for_router, agent_list)
    agent_slug_for_service = decision.primary_agent
    
    result = await run_service.create_chat_run(
        uid=uid,
        agent_slug=agent_slug_for_service,
        instance_id=req.instance_id,
        plan_type=req.plan_type,         # ❌ 用户手动传的
        plan_data=req.plan_data,         # ❌ 用户手动传的
        ...
    )

修改为:
    decision = await meta_router.route(text_for_router, agent_list)
    agent_slug_for_service = decision.primary_agent
    
    # ★ 核心修改: RouteDecision 完整灌入 plan_type + plan_data
    # 用户显式指定 instance_id 或 agent_slug 时，尊重用户选择但仍补 plan_data
    merged_plan_type = req.plan_type or decision.plan
    merged_plan_data = req.plan_data or {
        "complexity_level": decision.complexity_level,
        "sub_agents": decision.sub_agents,
        "need_verify": decision.need_verify,
        "confidence": decision.confidence,
        "strategy": decision.strategy,
    }
    
    result = await run_service.create_chat_run(
        uid=uid,
        agent_slug=agent_slug_for_service,
        instance_id=req.instance_id,
        plan_type=merged_plan_type,        # ✅ 从 meta_router 来
        plan_data=merged_plan_data,        # ✅ 从 meta_router 来
        ...
    )
```

#### 改动 5：`agents/chatbot/manifest.py` — ChatbotAgent 声明

```
文件: src/agentportcore/engine/agents/chatbot/manifest.py (或 base.py)

新增/修改:
    supported_plan_levels: tuple[str, ...] = ("direct",)
    can_orchestrate: bool = False
    is_subagent_capable: bool = False
```

### 5.2 改动量估算

```
改动 1 (agent.py):            +4 行 (2 个属性定义)
改动 2 (router.py):          +25 行 (过滤逻辑)
改动 3 (registry.py):        +10 行 (dict 构建)
改动 4 (core.py):            +15 行 -2 行 (传递逻辑)
改动 5 (chatbot manifest):    +3 行
─────────────────────────────────────
合计: ~55 行新增，~2 行删除
```

### 5.3 验证清单

| # | 验证项 | 方法 | 预期结果 |
|---|---|---|---|
| V1 | ChatbotAgent 声明正确 | `grep supported_plan_levels` 源码 | `("direct",)` |
| V2 | meta_router 过滤生效 | mock L3 query → 检查 primary 是否为 `can_orchestrate=True` 的骨架 | ChatbotAgent 不会被选为 L3 primary |
| V3 | RouteDecision 完整传递 | 单测 assert `run_service.create_chat_run.call_args.kwargs["plan_type"] == decision.plan` | ✅ pass |
| V4 | DagPlan 被触发 | 手动传 `plan_type="sequential"` + `plan_data={"sub_agents": [...]}` → 检查 run_executor 是否进 `_execute_dag_plan` | ✅ DagNode 级 SSE 事件推送 |
| V5 | DagNode 实际执行 | DagPlan 执行时，每个 DagNode 内部的 `run_dag_node` 被调用 → 内部 LangGraph 执行 → Run 完成 | ✅ 无错误 |
| V6 | 向后兼容 | 现有 a2a.py / mcp_server.py / sdk/client.py 调用 `create_chat_run(agent_slug="ChatbotAgent")` 不传 plan_type | ✅ plan_type=None → 单骨架直跑，不进 DAG |
| V7 | 全量单元测试 | `pytest tests/` | ✅ 全部 pass，无回归 |

---

## 六、Phase 1 — 骨架声明完整化 + API 暴露

### 6.1 改动清单

| # | 文件 | 改动 |
|---|---|---|
| 1 | `domain/entities/agent.py` | AgentManifest 新增 `supported_plan_levels` / `can_orchestrate` 校验逻辑（与 `is_subagent_capable` 的一致性检查） |
| 2 | `agents/chatbot/manifest.py` | ChatbotAgent 声明 `supported_plan_levels=("direct",)` / `can_orchestrate=False` / `is_subagent_capable=False` |
| 3 | `agents/router.py` | route() 复杂度过滤 + 骨架优先级评估（confidence × can_orchestrate 权重） |
| 4 | `server/routers/agents.py` (或 agent_config.py) | `GET /v1/agents` 响应新增 `supported_plan_levels` / `can_orchestrate` / `is_subagent_capable` 字段 |
| 5 | 前端 shared-lib | `AgentManifest` TS 接口同步新增 3 个字段 |
| 6 | admin-console | AgentInstances 页面根据 `supported_plan_levels` 展示"本实例支持的协作模式"标签 |

### 6.2 验证清单

| # | 验证项 | 预期结果 |
|---|---|---|
| V1 | `GET /v1/agents` 返回新字段 | ✅ `supported_plan_levels: ["direct"]` |
| V2 | meta_router 路由质量提升 | L3 query 不会选 ChatbotAgent，会降级或选 can_orchestrate=True 的骨架 |
| V3 | 前端类型同步 | `tsc --noEmit` 三端零错误 |

---

## 七、Phase 2 — Agent-as-Tools 模式

### 7.1 设计目标

让骨架可以声明自己是其他骨架的 tool，实现"骨架内部 ReAct 循环动态调用其他骨架"的能力。这是 **OpenAI Agents SDK / DeepAgents / Pydantic AI** 的核心模式，在本项目的两层嵌套架构中是 **DAG 引擎之外的"骨架内协作"补充**。

### 7.2 核心区别：Agent-as-Tools vs DAG 编排

| 维度 | Agent-as-Tools | DAG 编排 (DagPlan) |
|---|---|---|
| 调用方 | 骨架 LangGraph 内部的 ReAct 循环 | run_executor 引擎层 |
| 触发时机 | LLM 运行时自己决定调用 tool | meta_router 预先决定 DAG 结构 |
| 对话所有权 | 不转移，调用者拿到结果继续自己的对话 | 每个 DagNode 独立执行，输出传给下游 |
| 并行 | 单次 tool 调用是同步的（但 LangGraph 整体可以多轮） | DagPlan.waves 原生并行 |
| 适用场景 | "我需要查一下法务意见，作为我思考的一部分" | "需要法务和风控同时审查，再交叉验证" |
| 实现方式 | `@tool` 装饰器包一层 agent.invoke() | DagNode.agent_slug + run_dag_node |

### 7.3 实现方案

```python
# agents/base.py — BaseAgent 新增 as_tool() 方法

class BaseAgent(ABC):
    # ... 现有方法 ...
    
    def as_tool(self, *, name: str | None = None, description: str | None = None) -> Callable:
        """将骨架包装成 LangChain Tool，可被其他骨架的 ReAct 循环调用"""
        
        tool_name = name or f"{self.manifest.slug}_invoke"
        tool_desc = description or (
            f"Invoke {self.manifest.slug} agent with a task description. "
            f"Capabilities: {', '.join(self.manifest.capabilities)}"
        )
        
        @tool
        async def _invoke_agent(task: str, context_json: str = "{}") -> str:
            """Invoke this agent with a task and optional JSON context."""
            # 内部构建 messages → 自己的 LangGraph.invoke()
            # 这是一个独立的 agent 调用，不共享上层对话历史
            ...
            return result_text
        
        _invoke_agent.name = tool_name
        _invoke_agent.description = tool_desc
        return _invoke_agent
```

```python
# agents/deep_researcher/graph.py — DeepResearcherAgent 内部可以把 LegalReviewerAgent 当 tool

class DeepResearcherAgent(BaseAgent):
    def _default_tools(self, ctx: BaseContext) -> list[BaseTool]:
        tools = super()._default_tools(ctx)  # sandbox, kb_search, web_search...
        
        # ★ Agent-as-Tools: 如果 LegalReviewerAgent 已注册，加入工具列表
        if "LegalReviewerAgent" in self.agent_registry:
            legal_agent = self.agent_registry.get("LegalReviewerAgent")
            tools.append(legal_agent.as_tool(name="legal_review", 
                                             description="Invoke legal compliance review"))
        
        return tools
```

### 7.4 嵌套关系

```
Run (L4 full_orchestration)
└─ DagPlan wave 1: planner (DeepResearcherAgent)
   └─ LangGraph 内部 ReAct 循环:
      model → tool_call("web_search") → model → tool_call("legal_review" ← Agent-as-Tool!) → model
                                                  │
                                                  ▼
                                         LegalReviewerAgent._build_graph().invoke()
                                         [load → kb_search → compare → generate]
                                                  │
                                                  ▼
                                         返回: "法务合规意见: 第3.2条需修改..."
                                                  │
                                                  ▼
                                         model 继续自己的思考...
└─ DagPlan wave 2: asyncio.gather(legal_review, risk_assessment)  ← DAG 层又独立跑一遍
```

### 7.5 需要补的代码

| # | 文件 | 改动 |
|---|---|---|
| 1 | `agents/base.py` | 新增 `as_tool()` 方法 + `agent_registry` 注入引用 |
| 2 | `agents/registry.py` | 注册时建立骨架间引用（`_agent_registry_ref`） |
| 3 | `agents/chatbot/manifest.py` | 默认不开放 Agent-as-Tools（ChatbotAgent 是通用骨架，不适合作为 tool） |
| 4 | `domain/entities/agent.py` | AgentManifest 新增 `exposes_as_tool: bool = False` |

---

## 八、Phase 3 — 第一批专业骨架

### 8.1 DeepResearcherAgent（核心研究骨架，can_orchestrate=True）

```
_build_graph() 返回 StateGraph 5 节点:

[planner_node] → [web_search_node] ↔ [reflect_node] → [synthesis_node]
                        ↑                 │
                        └─────────────────┘
                   (reflect 不满意 → 回 search 补搜)

节点输入输出:
planner_node(input: user_query) → output: list[ResearchStep]
web_search_node(input: step) → output: SearchResult
reflect_node(input: [SearchResult]) → output: ReflectResult(is_sufficient: bool, gaps: list[str])
synthesis_node(input: [SearchResult], ReflectResult) → output: ResearchReport

supported_plan_levels: ("direct", "sequential", "plan_execute", "full_orchestration")
can_orchestrate: True          ← 有 planner 节点
is_subagent_capable: True
```

### 8.2 LegalReviewerAgent（法务审查子骨架）

```
_build_graph() 返回 StateGraph 4 节点:

[load_input_node] → [kb_search_node] → [compare_and_mark_node] → [generate_report_node]

supported_plan_levels: ("direct", "sequential", "full_orchestration")
can_orchestrate: False
is_subagent_capable: True
```

### 8.3 RiskAssessorAgent（风险评估子骨架）

```
_build_graph() 返回 StateGraph 4 节点:

[analyze_input_node] → [risk_matrix_node] → [score_node] → [report_node]

supported_plan_levels: ("direct", "sequential", "full_orchestration")
can_orchestrate: False
is_subagent_capable: True
```

### 8.4 CriticAgent（交叉验证骨架）

```
_build_graph() 返回 StateGraph 3 节点:

[load_results_node] → [cross_check_node] → [verdict_node]

supported_plan_levels: ("direct", "full_orchestration")
can_orchestrate: False
is_subagent_capable: True
```

### 8.5 验证清单

| # | 验证项 | 预期结果 |
|---|---|---|
| V1 | 骨架注册成功 | `agent_registry.list_slugs()` 包含 4 个新骨架 |
| V2 | DagPlan L3 触发 | meta_router 路由 "帮我做深度调研" → `plan="plan_execute"` → primary=`DeepResearcherAgent` |
| V3 | DagPlan L4 触发 | meta_router 路由 "调研+法务+风控" → `plan="full_orchestration"` → sub_agents 包含 Legal + Risk |
| V4 | DagNode 并行执行 | wave 2 的 legal + risk 同时开始 → finish 时间差 < 100ms |
| V5 | CriticAgent verify 生效 | DagPlan.verify_node 指定 CriticAgent → 执行交叉检查 |
| V6 | SSE 事件推送 | 前端收到 `dag_plan_built` / `node_start` / `node_complete` / `verify_result` 事件 |

---

## 九、Phase 4 — Handoffs + Group Chat 模式

### 9.1 Handoffs（对话所有权转移）

**设计意图：** 骨架运行时发现"这个问题该交给更专业的骨架"，主动 handoff。

```python
# agents/base.py — 新增 handoff 机制

class BaseAgent(ABC):
    def handoff(self, target_slug: str, *, context_filter: Callable | None = None) -> HandoffResult:
        """主动把对话所有权 handoff 给目标骨架"""
        # runtime 时触发 DagPlan 动态追加节点
        # 和 Agent-as-Tools 的区别: handoff 转移对话所有权，Agent-as-Tools 只是工具调用
        ...
```

**与 Agent-as-Tools 的核心区别：**

| 维度 | Agent-as-Tools | Handoffs |
|---|---|---|
| 对话所有权 | 不转移，调用者继续 | 转移，target 接管对话 |
| 结果返回方式 | tool 返回值 | 完整 Run 结果 |
| 内部机制 | LangChain Tool 函数调用 | runtime 时动态构建新 DagNode |
| 适用场景 | "我需要一个法务意见辅助思考" | "这个问题应该交给法务专家处理" |

### 9.2 Group Chat（多骨架共享对话历史）

**设计意图：** 多个骨架在同一个"群聊"里，由 Orchestrator（LLM 或规则）选下一个 speaker，所有 agent 互看完整对话历史。

```
DagPlan 新增 group_chat 模式:

plan_type="group_chat", plan_data={
    "participants": ["DeepResearcherAgent", "LegalReviewerAgent", "RiskAssessorAgent"],
    "rounds": 3,
    "orchestrator": "llm"  # LLM 选下一个 speaker
}

DagPlan waves 内节点可多轮:
    round 1: orchestrator 选 DeepResearcherAgent 发言 → 所有人看到
    round 2: orchestrator 选 LegalReviewerAgent 发言 → 所有人看到
    round 3: orchestrator 选 RiskAssessorAgent 发言 → 所有人看到
    round 4: DeepResearcherAgent 总结 → 最终结果
```

**与 DagPlan DAG 模式的核心区别：**

| 维度 | DagPlan DAG | DagPlan Group Chat |
|---|---|---|
| 对话历史 | DagNode 间隔离，input_mapping 映射 | 所有 agent 共享同一对话历史 |
| speaker 选择 | 拓扑排序预先决定 | Orchestrator 每轮动态选 |
| 循环 | ❌ 严格无环 | ✅ 多轮对话（有循环，但每轮新 speaker） |
| 适用场景 | 任务依赖明确（A→B→C） | brainstorming / 多方谈判 / 创意讨论 |

---

## 十、Phase 5 — A2A 协议 + Forked Subagents

### 10.1 A2A 协议对齐（Google 2026 Agent-to-Agent 标准）

```
A2A 核心端点:
├─ GET  /v1/agent-card        # 公开骨架能力描述 (JSON)
├─ POST /v1/tasks             # 异步任务提交
├─ GET  /v1/tasks/{id}        # 任务状态
├─ POST /v1/tasks/{id}/cancel # 取消任务
└─ Push Notifications         # task/progress/update 事件

Agent Card 示例 (对应 AgentManifest):
{
  "name": "DeepResearcherAgent",
  "description": "深度研究智能体，支持 web_search + kb_query + synthesis",
  "version": "1.0.0",
  "capabilities": ["research", "web_search", "kb_query"],
  "defaultInputModes": ["text"],
  "defaultOutputModes": ["text"],
  "skills": [
    { "id": "web_research", "name": "Web Research", "description": "..." },
    { "id": "kb_query", "name": "Knowledge Base Query", "description": "..." }
  ]
}

好处:
├─ 跨 AgentPortCore 实例互操作（不同团队的骨架可以互相调用）
├─ 跨框架互操作（LangGraph 骨架可以调 CrewAI 骨架）
└─ 标准化的 Agent 能力发现机制
```

### 10.2 Forked Subagents（继承上下文）

```
DeepAgents 2026 新能力: supervisor 创建子 agent 时，可以 fork（继承）当前 supervisor 的完整对话历史 + context。

本项目实现:
├─ run_dag_node() 新增 forked_context 参数
├─ DagNode 新增 inherit_from: str | None 字段 (继承哪个上游节点的 context)
├─ 子骨架实例 = 新的 AgentConfigInstance，但 context 合并链中多了一层 fork 继承
└─ 好处: 子骨架不用重新理解对话上下文，直接在 supervisor 的基础上继续工作
```

---

## 十一、可观测性与审计

### 11.1 SSE 事件流扩展

```
现有: step_tracer + otel_middleware + metrics
新增 (DAG 执行专属):

事件类型:
├─ dag_plan_built       { plan_type, waves_count, nodes_count, verify_node }
├─ dag_node_start       { node_id, agent_slug, wave_index, total_waves }
├─ dag_node_complete    { node_id, status, latency_ms, output_summary }
├─ dag_node_failed      { node_id, error, will_replan: bool }
├─ dag_replan_triggered { reason, new_nodes_count }
├─ dag_verify_result    { verify_node_id, verdict, checked_node_ids }
└─ dag_plan_complete    { total_latency_ms, nodes_completed, nodes_failed }

前端 Chat.vue 可以:
├─ 简单 UI: 显示 "深度调研中..." / "法务审查中..." / "交叉验证中..."
├─ 高级 UI: 显示 DAG 拓扑动画 + 节点状态实时更新
```

### 11.2 Metrics 标签扩展

```
现有: metrics.incr("run_created", labels={"agent_slug", "via"})
新增:
├─ metrics.incr("dag_plan_executed", labels={"plan_type", "complexity_level"})
├─ metrics.incr("dag_node_completed", labels={"agent_slug", "wave_index", "status"})
├─ metrics.incr("dag_replan_triggered", labels={"reason"})
├─ metrics.incr("dag_verify_failed")
└─ metrics.observe("dag_wave_latency_ms", labels={"wave_index"})
```

---

## 十二、风险与注意事项

| # | 风险 | 影响 | 缓解措施 |
|---|---|---|---|
| R1 | meta_router 路由质量不稳定 | DagPlan 结构不合理，执行效果差 | 骨架声明 `supported_plan_levels` + 路由 fallback 到 direct 模式 |
| R2 | DagNode 并行执行资源争用 | L4 多骨架同时跑 → 上下文切换/内存爆 | `max_subagent_depth` 限制 + `concurrency_limit` config + run_executor 全局 semaphore |
| R3 | DagPlan 执行时间过长 | LangGraph checkpoint + DagNode 持久化 → 长任务可恢复 | lease_manager 续租机制 + cancel_checker 定期检查 |
| R4 | Agent-as-Tools 递归调用 | A 调 B，B 又调 A → 无限循环 | `max_subagent_depth` + `blocked_tools` 实例级白名单 |
| R5 | 前端状态同步复杂度上升 | SSE 事件多了 DagPlan 专属事件 → Chat.vue 状态管理复杂 | shared-lib 统一封装 SSE 事件类型 + Chat.vue 只监听汇总事件 |
| R6 | A2A 协议版本迭代快 | Google A2A 可能改协议 | Agent Card 端点独立版本化 `/v1/agent-card` → `/v2/agent-card` |

---

## 十三、分阶段路线图总览

```
═══════════════════════════════════════════════════════════════════════
 Phase 0 — 打通 MetaRouter → DagPlan 通道          (~1 天, ~55 行代码)
═══════════════════════════════════════════════════════════════════════
 ✅ Dag 引擎全套已实现
 ❌ RouteDecision 未传入 run_service
 改动: agent.py + router.py + registry.py + core.py + chatbot manifest
 验证: 手动传 plan_type="sequential" 触发 DagPlan 执行
 风险: 低 (只改传递链路，不改 DAG 引擎本身)

═══════════════════════════════════════════════════════════════════════
 Phase 1 — 骨架声明完整化 + API 暴露               (~2 天)
═══════════════════════════════════════════════════════════════════════
 ❌ supported_plan_levels / can_orchestrate 未声明
 ❌ 前端/API 未暴露这些字段
 改动: agent.py 校验 + router.py 过滤 + agents.py API + 前端 TS + admin-console
 验证: meta_router L3 不会选 ChatbotAgent
 风险: 低 (向后兼容，未声明的骨架默认 ("direct",) + can_orchestrate=False)

═══════════════════════════════════════════════════════════════════════
 Phase 2 — Agent-as-Tools 模式                    (~2 天)
═══════════════════════════════════════════════════════════════════════
 ❌ BaseAgent.as_tool() 不存在
 ❌ 骨架间引用未建立
 改动: base.py as_tool() + registry.py 引用 + agent.py exposes_as_tool
 验证: DeepResearcherAgent 工具列表包含 legal_review tool
 风险: 中 (工具递归 → 需要 max_subagent_depth 保护)

═══════════════════════════════════════════════════════════════════════
 Phase 3 — 第一批专业骨架                         (~5 天)
═══════════════════════════════════════════════════════════════════════
 ❌ 只有 ChatbotAgent 一个骨架
 新增: DeepResearcherAgent + LegalReviewerAgent + RiskAssessorAgent + CriticAgent
 每个骨架: manifest.py + graph.py (_build_graph) + 单元测试
 验证: meta_router L3/L4 正确触发 → DagPlan → DagNode 并行
 风险: 中 (骨架内部 LangGraph 节点逻辑复杂 → 需要充分单元测试)

═══════════════════════════════════════════════════════════════════════
 Phase 4 — Handoffs + Group Chat                  (~3 天)
═══════════════════════════════════════════════════════════════════════
 ❌ 无对话所有权转移
 ❌ 无多骨架共享历史
 改动: base.py handoff() + DagPlan.group_chat 模式 + dag_exec 多轮驱动
 验证: handoff 后对话所有权正确转移；Group Chat 多轮 speaker 轮换
 风险: 中 (Group Chat 需要共享对话历史 → DagNode 输入隔离需要突破)

═══════════════════════════════════════════════════════════════════════
 Phase 5 — A2A 协议 + Forked Subagents            (~5 天)
═══════════════════════════════════════════════════════════════════════
 ❌ 无跨框架互操作
 ❌ 无上下文继承
 改动: /v1/agent-card + /v1/tasks 端点 + DagNode.inherit_from + forked_context
 验证: LangGraph 骨架调 CrewAI 骨架 → A2A task 提交成功
 风险: 高 (A2A 协议可能迭代 → 版本化端点 + 兼容性层)
```

---

## 十四、实施进度（滚动更新）

### Phase 0 ✅ 已完成（2026-10-29）

| 改动 | 文件 | 状态 | 验证结果 |
|---|---|---|---|
| 改动 1: AgentManifest 新增 supported_plan_levels / can_orchestrate | `engine/src/agentportcore/engine/domain/entities/agent.py` L81-82 | ✅ | import + 实例化验证通过 |
| 改动 1 延伸: BaseAgent 新增同名类属性 | `engine/src/agentportcore/engine/agents/base.py` L381-382 | ✅ | 默认值与 AgentManifest 一致 |
| 改动 3: agent_registry 注册时收集声明字段 | `engine/src/agentportcore/engine/agents/registry.py` L81-83 + L163-164 | ✅ | get_all() 返回包含 supported_plan_levels / can_orchestrate 字段 |
| 改动 5: ChatbotAgent 显式声明 | `engine/src/agentportcore/engine/agents/chatbot/graph.py` L25-27 | ✅ | is_subagent_capable=False, supported_plan_levels=("direct",), can_orchestrate=False |
| 改动 2: MetaRouter 骨架兼容性过滤 | `engine/src/agentportcore/engine/agents/router.py` L97-202 | ✅ | L3 正确过滤 can_orchestrate=False 骨架；L4 正确过滤 is_subagent_capable=False 骨架；空集 fallback ChatbotAgent |
| 改动 4: RouteDecision 完整传递 | `engine/src/agentportcore/engine/server/routers/core.py` L297-347 | ✅ | meta_router decision.plan / decision.sub_agents / decision.need_verify 等全部注入 run_service.plan_type / plan_data；向前兼容（req.plan_type 优先） |
| Run.plan_type / Run.plan_data 持久化 | Run 模型 + Postgres | ✅ | run.plan_type="sequential", run.plan_data={"complexity_level":"L2","sub_agents":["SubAgent"],...} 正确入库 |
| 全模块 import 回归 | 6 个核心模块 | ✅ 全部通过 | 无循环导入、无语法错误 |
| 向后兼容验证 | 不传 plan_type 时 | ✅ | Run.plan_type=None，不影响现有 L1 直接调用 |

**验证命令输出摘要：**
```
=== 2. ChatbotAgent 注册信息 ===
ChatbotAgent: supported_plan_levels=['direct'], can_orchestrate=False, is_subagent_capable=False

=== 3. MetaRouter 兼容性过滤 ===
L3 primary candidates: ['OrchestratorAgent']       ← 正确过滤 ChatbotAgent
L4 sub candidates (with subagent-capable): ['DeepResearcher', 'LegalAgent']

=== 4. RouteDecision → Run 持久化 ===
Run persisted: plan_type=sequential, plan_data={'strategy': 'hybrid', 'complexity_level': 'L2', ...}
✅ 全部通过
```

---

### Phase 0.5 ✅ 已完成（2026-10-29，端到端验证）

**重大发现：Phase 2 P0 的 DagRunner 集成早已实现于 `run_executor.py`！**

| 发现 | 文件 | 说明 |
|---|---|---|
| `execute_run` L141 已正确路由 plan_type | `run_executor.py` | `plan_type in ("plan_execute", "full_orchestration", "sequential")` → `_execute_dag_plan()` |
| `_execute_dag_plan` 完整实现 | `run_executor.py` L236+ | 从 `run.plan_data` 读 complexity_level/sub_agents/need_verify → `build_plan_from_query` → `execute_dag_with_replan` |
| DagPlan Builder 完整支持 L1-L4 | `dag_plan_builder_v2.py` | sequential: waves=[[step1], [step2]]；plan_execute: 3 wave 串行；full_orchestration: 5 node 带并行 wave + verify |
| DagExecutorV2 + replanner 完整 | `dag_exec_v2.py` + `replanner.py` | waves 并行执行、cancel_checker、node 级持久化 |

**全链路打通验证（Python 端到端测试）：**
```
1. MetaRouter: plan=sequential, complexity=L2, primary=ChatbotAgent, sub=['SubAgent']
2. Run created: run_id=...
3. Run loaded: plan_type=sequential, plan_data.complexity_level=L2
5. run_executor L141 logic: plan_type=sequential -> WILL route to _execute_dag_plan
6. DagPlan built: 2 nodes, waves=[['step1'], ['step2']]
✅ MetaRouter → RouteDecision → Run.plan_type → execute_run route → DagPlan builder 全链路打通!
```

### Phase 1 ✅ 已完成（2026-10-29）

| 改动 | 文件 | 状态 | 验证 |
|---|---|---|---|
| GET /v1/agents 暴露完整声明字段 | `agent_schemas.py` AgentInfoResponse + `core.py` list_agents | ✅ | 6 字段：supported_plan_levels / can_orchestrate / is_subagent_capable / exposes_as_tool / max_subagent_depth / capabilities |
| 前端 TS 同步 | shared-lib 类型生成 | ✅ | type-check 全通过 |
| `/market/agents` 端点完整声明字段 | `advanced.py` agent_market_list | ✅ | local_meta 注入 6 个字段 |
| `/a2a/.well-known/agent.json` 端点 | `protocol.py` a2a_discovery | ✅ | FastAPI TestClient 验证 200 |
| `/a2a/agent-cards` 端点完整字段 | `a2a.py` A2AAgentCard.to_json() | ✅ | supportedPlanLevels / canOrchestrate / exposesAsTool / isSubagentCapable / maxSubagentDepth 全部 camelCase 输出 |
| DeepResearcherAgent 骨架 | `agents/researcher/graph.py` | ✅ | can_orchestrate=True, max_subagent_depth=2, exposes_as_tool=True |
| MetaRouter L3/L4 正确选 DeepResearcherAgent | 自动生效 | ✅ | 集成测试验证 |
| LegalReviewerAgent 骨架 | `agents/legal/graph.py` | ✅ | 已注册 |
| RiskAssessorAgent 骨架 | `agents/risk/graph.py` | ✅ | 已注册 |
| CriticAgent 骨架 | `agents/critic/graph.py` | ✅ | max_subagent_depth=0, can_orchestrate=False |

### Phase 2 ✅ 已完成（2026-10-29）

| 改动 | 文件 | 状态 |
|---|---|---|
| BaseAgent.as_tool() | `base.py` L417-443 | ✅ | StructuredTool 返回 exposes_as_tool=True 骨架为 LangChain tool |
| SubAgentExecutor 委派执行 | `subagent_executor.py` | ✅ | 上下文继承 + 递归深度检查 |
| inherit_from 字段 | `domain/entities/dag.py` DagNode | ✅ | Forked Subagents 支持 |
| Forked Subagents 测试验证 | 集成测试 | ✅ | meta_router.route + max_subagent_depth |

### Phase 3 ✅ 已完成（2026-10-29）

| 改动 | 文件 | 状态 |
|---|---|---|
| DagPlan waves 并行执行 | `dag_exec_v2.py` | ✅ | DagPlan.waves + wave_semaphore |
| concurrency_limit + semaphore | `dag_exec_v2.py` _get_dag_exec_semaphore | ✅ | dag_wave_concurrency 配置 |
| verify_by 字段 | DagNode.verify_by | ✅ | 交叉验证节点支持 |

### Phase 4 ✅ 已完成（2026-10-29）

| 改动 | 文件 | 状态 |
|---|---|---|
| BaseAgent.handoff() | `base.py` L469-488 | ✅ | handoff_to + handoff tool factory |
| _execute_handoff_plan | `run_executor.py` L270+ | ✅ | Swarm handoff 执行路径 |
| GroupChatExecutor | `dag_exec_v2.py` | ✅ | round_robin + cancel_checker + event_bus |
| DagPlanBuilderV2.build_group_chat | `dag_plan_builder_v2.py` | ✅ | participants / rounds / primary_agent / orchestrator |

### Phase 5 ✅ 已完成（2026-10-29）

| 改动 | 文件 | 状态 |
|---|---|---|
| A2A 协议完整端点集合 | `protocol.py` + `a2a.py` | ✅ | agent.json / tasks CRUD / events / JSONRPC |
| A2AAgentCard 完整骨架映射 | `a2a.py` | ✅ | 15+ 字段 |
| A2ATask 异步任务 | `a2a.py` A2ATask + PostgresTaskRepo | ✅ | submit / get / cancel / events |
| Forked Subagents (inherit_from) | `domain/entities/dag.py` | ✅ | DagNode.inherit_from |

### 可观测性 ✅ 已完成（2026-10-29）

| 改动 | 文件 | 状态 |
|---|---|---|
| SSE dag_plan / dag_plan_complete | `dag_exec.py` | ✅ | 事件 payload 含 nodes / total_waves / primary_agent |
| SSE dag_wave_start / dag_wave_done | `dag_exec.py` | ✅ | wave_idx 正确 |
| SSE dag_node_start / dag_node_done | `dag_exec.py` | ✅ | 含 agent_slug |
| SSE group_chat_speaker / group_chat_complete | `dag_exec_v2.py` + `run_executor.py` | ✅ | 完整事件链 |
| SSE dag_replan_triggered | `replanner.py` | ✅ | |
| Metrics plan_type / wave_idx / node_count | `dag_exec.py` L31-85 | ✅ | observe + incr |
| DAG replay / debug 端点 | `advanced.py` dag_replay_snapshot | ✅ | get_dag_snapshot + 完整快照 |

### 测试覆盖 ✅ 已完成（2026-10-29）

| 测试套件 | 结果 |
|---|---|
| 后端 pytest 全量 | **852 passed, 130 skipped, 0 failed** |
| 前端 pnpm type-check（5 项目） | **全部 Done** |
| 多 Agent 编排集成测试（新增 27 个） | **27 passed** |

---

### 后续事项清单（2026-10-29 更新 — 全部完成）

| # | 事项 | 优先级 | 状态 |
|---|---|---|---|
| 1 | `/market/agents` + `/a2a/agent-cards` API 端点暴露完整声明字段 | P1 | ✅ 已完成 |
| 2 | BaseAgent.as_tool() 方法 | P1 | ✅ 已完成 |
| 3 | 资源争用保护（concurrency_limit + semaphore） | P1 | ✅ 已完成 |
| 4 | LegalReviewerAgent 骨架 | P2 | ✅ 已完成 |
| 5 | RiskAssessorAgent 骨架 | P2 | ✅ 已完成 |
| 6 | CriticAgent 骨架 | P2 | ✅ 已完成 |
| 7 | BaseAgent.handoff() 方法 | P2 | ✅ 已完成 |
| 8 | DagPlan.group_chat 模式 | P2 | ✅ 已完成 |
| 9 | SSE DagPlan 专属事件扩展 | P2 | ✅ 已完成 |
| 10 | Metrics DagPlan 专属标签 | P2 | ✅ 已完成 |
| 11 | 前端 Chat.vue DAG 执行进度 UI | P2 | ✅ 已完成 |
| 12 | DagPlan replay / debug 工具 | P2 | ✅ 已完成 |
| 13 | DagNode.inherit_from + Forked Subagents | P3 | ✅ 已完成 |
| 14 | `/v1/agent-card` A2A 端点 | P3 | ✅ 已完成 |
| 15 | `/v1/tasks` A2A 异步任务端点 | P3 | ✅ 已完成 |

---

## 十五、相关文档索引

| 文档 | 定位 | 关联度 |
|---|---|---|
| `agent-instance-selection-integration.md` | 实例下拉框改造 + Run 新增 instance_id | ⭐⭐⭐ Phase 0 前置 |
| `fused-optimal-agent-architecture.md` | 融合最优方案整体架构设计 | ⭐⭐⭐ 本方案的顶层设计来源 |
| `scheme2-three-layer-hexagon-dynamic-core-domain.md` | 三层六边形动态核心域 | ⭐⭐ DCHA 架构原则来源 |
| 本文档 | 多 Agent 编排升级方案（Phase 0-5） | ⭐⭐⭐ 直接实施文档 |