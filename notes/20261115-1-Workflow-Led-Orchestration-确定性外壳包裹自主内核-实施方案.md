# Workflow-Led Orchestration 实施方案 —— 确定性外壳包裹自主内核

## 一、背景与目标

### 1.1 现状问题

当前编排引擎以单张 LangGraph（`unified_orchestrator`）承载从触发、分析、规划、安全门禁、执行、校验到协同的全链路。该实现存在以下结构性问题：

- **确定性骨架与自主规划混杂**：主链路重规划（`Replanner.replan_on_failure`，`replanner.py:236`）直接产出全新 `DagPlan` 替换 `current_plan`（`dag_exec.py:362`），缺乏"主流程不可变"的机制保证。`DagPlanPatch` / `DagPlanPatchApplicatorV2`（`patch_applicator.py`）虽已具备版本化与应用能力，但主链路未走 Patch 路径，且均无作用域校验。
- **SLA 与审批逻辑散落**：超时逻辑仅存在于 `ApprovalRequest.timeout_at`（`hitl_service.py:29`）与 `asyncio_scheduler`，未作为主流程一等节点统一管理。
- **标准化 SOP 无法复用**：规划器只能产出 `DagNode`（`dag.py:169`），`FlowNodeType` 仅支持 START/END/AGENT/CODE/CONDITION/PARALLEL/LOOP（`flow.py:11`），缺乏调用固定子流程模板的能力，导致订单、请假、调度等重复流程每次都重新规划。
- **人工审批与安全门禁耦合**：`security_gate` 模块直接 `from langgraph.types import interrupt`（`security_gate.py:9`），将人工等待写死在门禁内，风险判定与人工审批流程无法独立演进。
- **事件未分层**：`EventBusPort.publish(run_id, event_type, payload)`（`event_bus.py:22`）按 run_id 发布，主流程事件与内核事件共用同一命名空间，人工操作台难以同时呈现外壳进度与内核动态 DAG。
- **状态全局共享**：`OrchestratorState`（`unified_orchestrator.py:93`）将 plan、dag_plan、risk_level、approval 等字段平铺在同一状态字典中，内核可直接读写外壳字段。

### 1.2 目标

构建"主 Workflow（确定性外壳）+ Plan 规划模块（自主内核）"的嵌套编排模型：

- 主 Workflow 固定 DAG 骨架，承载触发、SLA 计时、人工审批、合规闭环；
- Plan 内核自主拆解复杂目标、动态生成 `DagPlan`，可按需调用子 Workflow（SOP 模板）；
- Plan 不能修改主 Workflow 骨架（由 `scope` 作用域机制强制保证）；
- 所有执行统一走主链路执行器 `_execute_dag_waves` + `run_dag_node`（执行模式路由增强），事件收敛到统一事件总线与人工操作台。

### 1.3 适用场景

复杂任务本身需要走审批、合规管控，过程中穿插订单、调度等标准化 SOP 的业务场景。

---

## 二、核心原理：嵌套范式，而非二选一

### 2.1 范式定义

主 Workflow 是外层固定 DAG（确定性外壳），内部嵌入一个特殊节点拉起 Plan 规划模块（自主内核）。Plan 自主拆解目标、动态生成 `DagPlan`，规划过程中可按需调用子 Workflow（SOP 固定 DAG 模板）。Plan 不能修改外层主 Workflow 骨架。

**关键原则**：嵌套而非二选一。外壳提供确定性边界（审批、SLA、合规），内核提供自主性（动态拆解、重规划、SOP 调用）。

### 2.2 边界契约

| 边界维度 | 主 Workflow（外壳） | Plan 内核 |
|---------|---------------------|-----------|
| DAG 形态 | 固定 `FlowDefinition`，启动后骨架不可变 | 动态 `DagPlan`，`Replanner` 产出新 DagPlan，经 `ScopeGuard` 校验后替换 |
| 状态作用域 | `state.outer.*` 命名空间 | `state.kernel.*` 命名空间，隔离 |
| 修改权限 | 不可被内核修改（`scope="outer"` 受保护） | 可修改自身产出的 `DagPlan`（`scope="kernel"`） |
| 节点类型 | START/PLAN/SECURITY_GATE/APPROVAL/EXECUTE/SLA/CLOSURE/END | DagNode + SUBFLOW 节点 |
| 事件命名空间 | `wf.{run_id}.*` | `kernel.{run_id}.*` |
| 审计级别 | 全量哈希链审计（`AuditLogger.chain_hash`） | 关键决策审计 |
| 生命周期 | 与 run 同生命周期 | 由 plan 节点拉起，execute 节点后可终止 |

### 2.3 不可变性保证

"Plan 不能修改外层骨架"由机制保证，而非约定：

1. 每个 `FlowNode` / `DagNode` 带 `scope` 字段（`outer` / `kernel`）；
2. `ScopeGuard` 在 `Replanner` 产出新 `DagPlan` 后校验，若新 plan 修改/删除了 `scope == outer` 的节点则直接拒绝并记录审计；
3. 主 Workflow 骨架节点在 `FlowDefinition.validate()` 中校验必须全部为 `scope="outer"`；
4. Plan 内核产出的 `DagPlan` 中所有节点自动标记 `scope="kernel"`。

### 2.4 与现有构件的关系

本范式不重写底座，而是对现有构件做分层编排：

| 现有构件 | 所在层 | 复用方式 |
|---------|--------|---------|
| `FlowDefinition` / `FlowNode` / `FlowEdge` | 外壳层 | 主 Workflow 骨架的实体化载体 |
| `DagPlan` / `DagNode` / `DagPlanPatch` | 内核层 | Plan 动态规划产物；重规划当前用 `ScopeGuard` 对比新旧 DagPlan，`DagPlanPatch` 为可选演进 |
| `_execute_dag_waves` + `run_dag_node`（五种执行模式路由待接入） | 统一底座 | execute 节点执行内核 DagPlan（主链路当前执行器） |
| `PlanCompiler`（四校验三优化） | 内核层 | Plan 产出 DagPlan 后的编译校验 |
| `HITLApprovalService` | 外壳层 | approval 节点的审批闭环服务 |
| `EventBusPort` / `pg_event_bus` | 统一底座 | 事件总线，增加命名空间分层 |
| `AuditLogger` | 外壳层 | 全链路审计 + 哈希防篡改 |
| `FlowRepositoryPort` / `PostgresFlowRepository` | 外壳层 | 主 Workflow 外壳 + SOP 模板 PG 持久化（当前仅有 InMemory，需补 PG 实现） |
| `FlowLoader` | 外壳层 | 运行时从 PG 动态加载 FlowDefinition，LRU 缓存 + 版本失效热更新 |
| `Replanner`（S1-S6 策略） | 内核层 | 内核 DagPlan 重规划 |
| `PlanMemory`（`PlanMemoryRetriever` + `store`） | 内核层 | L1~L4 历史成功 DagPlan 匹配数据源（全等级优先路径） |
| `ExecutionMode`（ISOLATED/COLLABORATIVE/FEDERATED/HANDOFF/CONDITIONAL） | 内核层 | DagNode 的执行模式 |

---

## 三、总体架构

### 3.1 分层架构图

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          接入层 (Access Layer)                                │
│   API Gateway · WebSocket · 人工操作台 · SDK · A2A Protocol                 │
└──────────────────────────────────┬──────────────────────────────────────────┘
                                   │ run_id, query, context
                                   ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│              主 Workflow 外壳层 (Deterministic Shell)                         │
│              FlowDefinition · scope="outer" · 启动后骨架不可变                │
│                                                                              │
│  ┌──────────┐   ┌──────────────────┐   ┌──────────────┐   ┌──────────────┐  │
│  │ trigger  │──▶│      plan        │──▶│security_gate │──▶│   approval   │  │
│  │ (START)  │   │  拉起内核(PLAN)  │   │ 风险分级     │   │ HITL 闭环    │  │
│  │          │   │                  │   │ (复用风险检测)│   │(HITLApproval)│  │
│  └────┬─────┘   └───────┬──────────┘   └──────────────┘   └──────┬───────┘  │
│       │ 启动守护          │ 拉起内核                                │ approved │
│       ▼                  ▼                                        ▼          │
│  ┌──────────────┐  ┌─────────────────┐                  ┌──────────────────┐│
│  │ sla_monitor  │  │  Plan 内核模块   │                  │     execute      ││
│  │ (后台守护)   │  │  (自主内核)      │                  │ 调用 _execute_dag││
│  │ is_guardian  │  └─────────────────┘                  │ waves+run_dag_node││
│  └──────┬───────┘                                        └────────┬─────────┘│
│         │ 超时中断                                                 │          │
│         └──────────────────────────────────────────────────────────┘          │
│                                                              │              │
│  ┌──────────┐   ┌──────────┐                                 │              │
│  │   end    │◀──│ closure  │◀────────────────────────────────┘              │
│  │  (END)   │   │ (合规闭环)│   stop 守护                                    │
│  └──────────┘   └──────────┘                                                │
│                                                                              │
│  外壳状态命名空间: state.outer.{run_id, query, risk_level, approval_result,  │
│                              sla_deadline, compliance_status, dag_plan_ref}  │
│                                                                              │
│  四层门禁: security_gateway.verify_four_layer_gate() (trigger 节点, 准入控制)  │
└──────────────────────────────────┬──────────────────────────────────────────┘
                                   │
                                   ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│              Plan 内核层 (Autonomous Kernel)                                  │
│              DagPlan · scope="kernel" · 可动态重规划                          │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  规划入口 (build_plan_from_query, dag_plan.py:57)                    │    │
│  │  ├─ Step1 (L1~L4): PlanMemory 匹配                                   │    │
│  │  │         (PlanMemoryRetriever.retrieve, 按 complexity 过滤)        │    │
│  │  │         └─ 命中: 复用历史 DagPlan, 替换 agent_slug                │    │
│  │  ├─ Step2 (L1/L2 未命中): 固定 DAG 模板匹配                          │    │
│  │  │         (增强 build_plan_from_query, 按 plan_type 匹配)           │    │
│  │  │         └─ 命中: 使用预置固定模板                                  │    │
│  │  └─ Step3 (兜底):                                                    │    │
│  │            ├─ L1/L2: 原硬编码模板 (单节点/两步串行)                   │    │
│  │            └─ L3+:  LLM 规划 (复用 _build_llm_plan / planner_agent)  │    │
│  │                          │                                            │    │
│  │                          ▼                                            │    │
│  │  PlanCompiler.compile()  (四校验三优化, 需接入主链路)                  │    │
│  │  ├─ Topology / Capability / Causal / Security 校验                    │    │
│  │  └─ WaveBalance / Cost / Latency 优化                                 │    │
│  │                          │ 通过                                       │    │
│  │                          ▼                                            │    │
│  │                  DagPlan 输出 (scope=kernel)                          │    │
│  │                          │                                            │    │
│  │            校验失败/执行异常 │                                            │    │
│  │                          ▼                                            │    │
│  │  Replanner.replan_on_failure (S1-S6 策略, replanner.py:236)          │    │
│  │  产出: 全新 DagPlan (非 Patch)                                        │    │
│  │                          │                                            │    │
│  │                          ▼                                            │    │
│  │  ScopeGuard.validate_replan() (新增, 作用域校验)                       │    │
│  │  ├─ outer 节点不可被删除/修改                                          │    │
│  │  └─ outer 节点依赖边不可变                                             │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
│                                                                              │
│  内核状态命名空间: state.kernel.{dag_plan, plan_metadata, replan_round,      │
│                              node_results, blackboard}                       │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  DagPlan 节点类型 (执行: _execute_dag_waves + run_dag_node)          │    │
│  │  ├─ DagNode (agent_slug, execution_mode, depends_on, causes)         │    │
│  │  │   execution_mode 路由: ISOLATED/COLLABORATIVE/FEDERATED/          │    │
│  │  │                       HANDOFF/CONDITIONAL (待接入 run_dag_node)   │    │
│  │  └─ SubflowNode (subflow_id, input_mapping, output_key)              │    │
│  │       │  递归拉起 SOP 模板                                            │    │
│  │       ▼                                                              │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
└──────────────────────────────────┬──────────────────────────────────────────┘
                                   │
                                   ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│              SOP 子流程层 (Standard Operating Procedures)                     │
│              FlowDefinition 模板库 · scope="outer" · 骨架不可变               │
│                                                                              │
│  ┌────────────┐ ┌────────────┐ ┌────────────┐ ┌────────────┐               │
│  │ 订单流程   │ │ 请假流程   │ │ 调度流程   │ │ 审批流程   │  ...           │
│  │ order_sop  │ │ leave_sop  │ │ schdl_sop  │ │ appr_sop   │               │
│  └─────┬──────┘ └─────┬──────┘ └─────┬──────┘ └─────┬──────┘               │
│        │              │              │              │                       │
│        └──────────────┴──────┬───────┴──────────────┘                       │
│                              ▼                                                │
│              FlowRepositoryPort 持久化 (save/get/list_all)                    │
│              当前: InMemoryFlowRepository → 需补 PostgresFlowRepository      │
└──────────────────────────────────┬──────────────────────────────────────────┘
                                   │
                                   ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│              统一底座层 (Unified Foundation)                                  │
│                                                                              │
│  ┌──────────────────────┐  ┌──────────────────┐  ┌──────────────────┐      │
│  │ 主链路 DAG 执行器    │  │ EventBusPort     │  │ StateStore       │      │
│  │ _execute_dag_waves   │  │ wf/kernel 命名空间│  │ 外壳/内核隔离    │      │
│  │ + run_dag_node       │  │ pg_event_bus     │  │ PostgreSQL/Redis │      │
│  │ ExecutionMode 路由   │  │                  │  │                  │      │
│  │ (待接入五种模式)     │  │                  │  │                  │      │
│  └──────────────────────┘  └──────────────────┘  └──────────────────┘      │
│                                                                              │
│  ┌──────────────────────┐  ┌──────────────────┐  ┌──────────────────┐      │
│  │ PlanCompiler         │  │ AuditLogger      │  │ Agent 调度集群   │      │
│  │ 四校验三优化         │  │ 哈希链防篡改     │  │ SubagentExecutor │      │
│  │ (需接入主链路)       │  │ chain_hash       │  │ Blackboard       │      │
│  └──────────────────────┘  └──────────────────┘  └──────────────────┘      │
│                                                                              │
│  ┌──────────────────────┐  ┌──────────────────┐  ┌──────────────────┐      │
│  │ PlanMemory           │  │                  │  │                  │      │
│  │ 历史计划存储/检索    │  │                  │  │                  │      │
│  │ PlanMemoryRetriever  │  │                  │  │                  │      │
│  │ (PG Hybrid Search)   │  │                  │  │                  │      │
│  └──────────────────────┘  └──────────────────┘  └──────────────────┘      │
│                                                                              │
│  ┌──────────────────────┐  ┌──────────────────┐  ┌──────────────────┐      │
│  │ security_gateway     │  │ HITLApprovalSvc  │  │ 观测/HITL操作台  │      │
│  │ 四层门禁校验         │  │ 审批闭环         │  │ 外壳+内核双视图  │      │
│  │ verify_four_layer_   │  │ pending/approved │  │                  │      │
│  │ gate() (函数调用)    │  │ /rejected/timeout│  │                  │      │
│  └──────────────────────┘  └──────────────────┘  └──────────────────┘      │
└─────────────────────────────────────────────────────────────────────────────┘
```

### 3.2 主 Workflow 节点清单

| 节点 | 类型 | scope | 职责 | 输入 | 输出 | 可被内核修改 |
|------|------|:-----:|------|------|------|:---:|
| trigger | START | outer | 接收触发，初始化 run 上下文 | query, context | run_id, sla_deadline | 否 |
| plan | PLAN | outer | 拉起 Plan 内核，接收 DagPlan | query, context | dag_plan_ref, plan_metadata | 否 |
| security_gate | SECURITY_GATE | outer | 风险分级，产出 risk_level | dag_plan_ref | risk_level(LOW/MEDIUM/HIGH/CRITICAL) | 否 |
| approval | APPROVAL | outer | 按 risk_level 走 HITL 审批闭环 | risk_level | approval_result(approved/rejected/timeout) | 否 |
| execute | EXECUTE | outer | 执行内核 DagPlan，调用 _execute_dag_waves | dag_plan_ref, approval_result | execution_result | 否 |
| sla_monitor | SLA | outer | 后台守护节点（is_guardian=True），trigger 时启动全程计时，超时发中断信号跳转 closure，closure 时停止 | sla_deadline | sla_expired + interrupt | 否 |
| closure | CLOSURE | outer | 审计、脱敏、资源释放、合规校验 | 全量状态 | compliance_status | 否 |
| end | END | outer | 流程结束 | — | — | 否 |

### 3.3 主 Workflow 边路由

```
trigger ──▶ plan ──▶ security_gate ──▶ approval
                                              │
                              ┌───────────────┼───────────────┐
                              │ approved      │ rejected      │ timeout
                              ▼               ▼               ▼
                           execute ────────────────────────▶ closure ──▶ end
```

- `approval` 节点根据 `risk_level` 决定审批策略：
  - `LOW`：自动通过，直接到 `execute`
  - `MEDIUM`：异步通知，不阻塞，直接到 `execute`
  - `HIGH`：阻塞等待人工审批，结果驱动路由
  - `CRITICAL`：阻塞审批 + 多级审批
- `sla_monitor` 为**后台守护节点**：在 `trigger` 节点启动时创建定时任务，全程计时，超时后向当前执行节点发中断信号并跳转 `closure`，不作为顺序节点出现在主链路上
- `execute` 完成后进入 `closure` 合规闭环

### 3.4 数据流时序

```
T0  trigger     初始化 run 上下文，设置 sla_deadline，启动 sla_monitor 后台守护
T1  plan        拉起 Plan 内核 → 三级阶梯规划（PlanMemory 匹配 → L1/L2 固定模板匹配 / L3+ LLM → 兜底）→ PlanCompiler 校验 → 产出 DagPlan(scope=kernel) → 写内核状态
T2  security_gate  读 DagPlan → 风险分级 → risk_level
T3  approval    读 risk_level → HITL 闭环 → approval_result
T4  execute     读 DagPlan + approval_result → _execute_dag_waves 执行 → 写执行结果；sla_monitor 守护全程计时，超时发中断信号 → 降级到 closure
T5  closure     审计落库 → 脱敏清理 → 资源释放 → 合规校验 → 停止 sla_monitor 守护
T6  end         流程结束
```

---

## 四、落地实施细则

### 4.1 主 Workflow 外壳实体化（FlowDefinition）

**当前主链路现状：**

- 主流程以单张 LangGraph `StateGraph`（`unified_orchestrator`）承载全链路，未用 `FlowDefinition` 实体化；
- `FlowDefinition` / `FlowNode` / `FlowEdge`（`flow.py`）已存在，但仅用于 SOP 模板，未作主外壳；
- `FlowNodeType` 仅 START/END/AGENT/CODE/CONDITION/PARALLEL/LOOP，无外壳控制节点类型，无 `scope` 字段。

将主流程建模为 `FlowDefinition` 实例（复用 `engine/domain/entities/flow.py` 中已存在的 `FlowDefinition`）。

**扩展 `FlowNodeType`（`flow.py:11`）：**

```python
class FlowNodeType(StrEnum):
    START = "start"
    END = "end"
    AGENT = "agent"
    CODE = "code"
    CONDITION = "condition"
    PARALLEL = "parallel"
    LOOP = "loop"
    # 新增：外壳控制节点
    PLAN = "plan"
    SECURITY_GATE = "security_gate"
    APPROVAL = "approval"
    EXECUTE = "execute"
    SLA = "sla"
    CLOSURE = "closure"
    # 新增：子流程调用（内核可用）
    SUBFLOW = "subflow"
```

**扩展 `FlowNode`（`flow.py:30`）增加 scope 字段：**

```python
@dataclass
class FlowNode:
    node_id: str
    node_type: FlowNodeType
    scope: Literal["outer", "kernel"] = "outer"  # 新增
    is_guardian: bool = False  # 新增：守护节点（如 sla_monitor），不参与主链路 edges 顺序执行
    label: str = ""
    agent_slug: str | None = None
    # ... 其余字段不变
```

**`FlowNode.validate()` 增加 scope 校验：**

```python
def validate(self) -> list[str]:
    errors: list[str] = []
    # ... 现有校验
    # 外壳控制节点必须 scope="outer"
    outer_only_types = {FlowNodeType.PLAN, FlowNodeType.SECURITY_GATE,
                        FlowNodeType.APPROVAL, FlowNodeType.EXECUTE,
                        FlowNodeType.SLA, FlowNodeType.CLOSURE}
    if self.node_type in outer_only_types and self.scope != "outer":
        errors.append(f"FlowNode {self.node_id}: {self.node_type} 类型必须 scope='outer'")
    return errors
```

**`FlowDefinition.validate()` 增加骨架完整性校验：**

```python
def validate(self) -> list[str]:
    errors: list[str] = []
    # ... 现有校验
    # 主 Workflow 骨架节点必须全部 scope="outer"
    outer_node_types = {FlowNodeType.START, FlowNodeType.PLAN,
                        FlowNodeType.SECURITY_GATE, FlowNodeType.APPROVAL,
                        FlowNodeType.EXECUTE, FlowNodeType.SLA,
                        FlowNodeType.CLOSURE, FlowNodeType.END}
    for node in self.nodes:
        if node.node_type in outer_node_types and node.scope != "outer":
            errors.append(f"FlowDefinition {self.flow_id}: 骨架节点 {node.node_id} 必须 scope='outer'")
    # 守护节点（is_guardian=True）不能出现在 edges 中
    guardian_ids = {n.node_id for n in self.nodes if n.is_guardian}
    for edge in self.edges:
        if edge.source in guardian_ids or edge.target in guardian_ids:
            errors.append(f"FlowDefinition {self.flow_id}: 守护节点 {edge.source if edge.source in guardian_ids else edge.target} 不能参与 edges 顺序链")
    return errors
```

**主 Workflow 骨架定义（固定不可变）：**

```python
MAIN_WORKFLOW = FlowDefinition(
    flow_id="main_workflow",
    name="Main Workflow (Deterministic Shell)",
    version="1.0.0",
    nodes=[
        FlowNode(node_id="trigger", node_type=FlowNodeType.START, scope="outer"),
        FlowNode(node_id="plan", node_type=FlowNodeType.PLAN, scope="outer"),
        FlowNode(node_id="security_gate", node_type=FlowNodeType.SECURITY_GATE, scope="outer"),
        FlowNode(node_id="approval", node_type=FlowNodeType.APPROVAL, scope="outer"),
        FlowNode(node_id="execute", node_type=FlowNodeType.EXECUTE, scope="outer"),
        FlowNode(node_id="sla_monitor", node_type=FlowNodeType.SLA, scope="outer", is_guardian=True),  # 后台守护节点，不在主链路 edges 中
        FlowNode(node_id="closure", node_type=FlowNodeType.CLOSURE, scope="outer"),
        FlowNode(node_id="end", node_type=FlowNodeType.END, scope="outer"),
    ],
    edges=[
        FlowEdge(from_node="trigger", to_node="plan"),
        FlowEdge(from_node="plan", to_node="security_gate"),
        FlowEdge(from_node="security_gate", to_node="approval"),
        FlowEdge(from_node="approval", to_node="execute", condition="approved"),
        FlowEdge(from_node="approval", to_node="closure", condition="rejected|timeout"),
        FlowEdge(from_node="execute", to_node="closure"),
        FlowEdge(from_node="closure", to_node="end"),
    ],
    start_node_id="trigger",
    end_node_id="end",
)
```

**融合模式（FlowDefinition 外壳 + run_executor 执行驱动）：**

主 Workflow 外壳采用 **"FlowDefinition 作为骨架配置，run_executor 作为执行驱动"** 模式，不引入第二套执行引擎：

- `FlowDefinition`（MAIN_WORKFLOW）仅定义外壳骨架（节点 + 边 + scope + is_guardian），作为配置由 `MainWorkflowBuilder` 固化；
- `run_executor.execute_run` 读取 MAIN_WORKFLOW 骨架，按 `FlowNodeType` 分派到对应处理函数：
  - `PLAN` → 拉起 Plan 内核（`build_plan_from_query` + 三级阶梯 + PlanCompiler）
  - `SECURITY_GATE` → 风险分级
  - `APPROVAL` → HITL 审批闭环
  - `EXECUTE` → `_execute_dag_waves` + `run_dag_node` 执行内核 DagPlan
  - `CLOSURE` → 审计/脱敏/释放/合规校验
- 守护节点（`is_guardian=True`，如 sla_monitor）由 run_executor 在 trigger 时启动后台任务，不参与 edges 顺序执行；
- 内核 DagPlan 仍由 `_execute_dag_waves` 执行，与外壳执行器（run_executor）为同一驱动，无双引擎协同问题。

**落地步骤：**

1. 在 `FlowNode` 增加 `scope: Literal["outer", "kernel"]` 字段，默认 `"outer"`；增加 `is_guardian: bool = False` 字段，标记守护节点；
2. 扩展 `FlowNodeType` 增加 PLAN / SECURITY_GATE / APPROVAL / EXECUTE / SLA / CLOSURE / SUBFLOW；
3. 在 `FlowNode.validate()` 中校验外壳控制节点必须 `scope="outer"`；
4. 在 `FlowDefinition.validate()` 中校验骨架节点必须全部为 `scope="outer"`，且守护节点（`is_guardian=True`）不参与 edges 顺序链；
5. 提供 `MainWorkflowBuilder` 工厂，固化上述骨架，不允许外部修改；
6. `run_executor.execute_run` 读取 MAIN_WORKFLOW 骨架，按 `FlowNodeType` 分派到对应处理函数（融合模式，不引入第二套执行引擎）；
7. 主 Workflow 启动后，骨架节点不可被 `DagPlanPatch` 修改。

### 4.2 规划节点：内核唯一入口

主 Workflow 的 `plan` 节点是拉起 Plan 内核的唯一入口。

**当前主链路现状（`run_executor.execute_run` → `_execute_dag_plan`）：**

- 规划入口是 `build_plan_from_query(complexity_level, plan_type, primary_agent, sub_agents, need_verify)`（`dag_plan.py:57`），**纯模板化**：L1 单节点、L2 两步串行、L3 analyze→implement→integrate、L4 并行 implement_a/b；
- 无 LLM 参与规划，无 `PlanCompiler` 校验，`DagPlan` 直接进入执行；
- `PlanCompiler`（`plan_compiler.py`）代码已存在但**未被主链路调用**。

**本方案改造目标：**

1. **所有复杂度等级（L1~L4）统一先做 PlanMemory 匹配**（复用 `PlanMemoryRetriever.retrieve()`，按 `complexity` 过滤历史成功 DagPlan），命中则复用；
2. PlanMemory 未命中时：
   - **L1/L2**：优先做固定 DAG 的 workflow 模板匹配（增强 `build_plan_from_query`，按 `plan_type` / query 特征匹配预置模板），未匹配上则走原 L1/L2 硬编码模板逻辑；
   - **L3+**：走 LLM 规划（可复用 `unified_orchestrator.py` 的 `_build_llm_plan` 或 `planner_agent`）；
3. 所有 `DagPlan` 产出后统一经过 `PlanCompiler.compile()` 四校验三优化，校验失败则触发重规划或上交人工；
4. 规划逻辑限制在内核状态命名空间内。

**规划策略（三级阶梯）：**

```
用户提问
  │
  ▼
Step 1 (L1~L4 全等级): PlanMemory 匹配
  ├─ 命中 → 复用历史 DagPlan（替换 agent_slug）→ PlanCompiler 校验
  └─ 未命中
       │
       ├─ L1/L2 → Step 2: 固定 DAG 模板匹配（增强 build_plan_from_query，按 plan_type 匹配）
       │           ├─ 命中 → 使用预置模板 → PlanCompiler 校验
       │           └─ 未命中 → Step 3: 原硬编码模板（L1 单节点 / L2 两步串行）
       │
       └─ L3+ → Step 3: LLM 规划（复用 _build_llm_plan / planner_agent）
```

**PlanMemory 模板匹配（L1~L4 统一优先路径）：**

- **复用范围**：所有复杂度等级（L1~L4）统一先做 PlanMemory 匹配。依据：`PlanMemoryRetriever.retrieve(complexity=...)` 的 `complexity` 参数为 `str | None`（`plan_memory.py:126`），SQL 层 `AND ($3::text IS NULL OR p.complexity = $3)` 支持任意等级过滤；
- **数据源**：复用 `PlanMemoryRetriever.retrieve()`（`config_loader/plan_memory.py:121`），PG Hybrid Search（RRF 融合 + 时间衰减），已支持按 `complexity` 过滤，返回 `plan_json`（完整历史 DagPlan）、`success_rate`、`final_score`；
- **持久化现状**：主链路 DAG 执行完成后已自动 `plan_mem.store()`（`run_executor.py:627`），`success` 由节点完成率判定，历史计划持续累积；
- **匹配条件**（建议）：`final_score >= plan_memory_min_success_rate`（复用现有配置，默认 0.3）且 `success_rate >= 0.8`；
- **字段适配**：命中后将历史 DagPlan 中的 `agent_slug` 替换为当前任务指定的 `primary_agent` / `sub_agents`，其余拓扑保持不变；
- **冷启动兜底**：新环境 PlanMemory 为空时匹配总是失败，回退到各等级对应路径（L1/L2 固定模板匹配 / L3+ LLM），行为与现状一致，无风险。

> **PlanMemory 必要性评估**：PlanMemory 是历史成功 DagPlan 的唯一数据源，所有等级复用都依赖它。但 PlanMemory（存储 + 检索）代码已存在且已接入主链路，**本方案无需新建，仅需复用并补充匹配逻辑与 agent 字段适配**。

**固定 DAG 的 workflow 模板匹配（L1/L2 PlanMemory 未命中后的第二路径）：**

- **现状**：`build_plan_from_query` 有 `plan_type` 参数但函数体内未使用（仅按 `complexity_level` 分支），L1/L2 当前只有单一硬编码模板（L1 单节点、L2 两步串行）；项目中无预定义 workflow 模板库（`InMemoryFlowRepository` 启动时为空）；
- **改造**：增强 `build_plan_from_query`，按 `plan_type` 或 query 特征从预置固定 DAG 模板中匹配（如：单步执行型、两步串行型、带验证型等），匹配命中则使用对应模板；
- **兜底**：模板匹配未命中时，走原 L1/L2 硬编码模板逻辑（L1 单节点、L2 两步串行），确保行为不退化。

**输入契约：**

```python
@dataclass
class PlanNodeInput:
    query: str                    # 用户目标
    context: dict[str, Any]       # 运行上下文（run_id, thread_id, project_id 等）
    kernel_state_handle: KernelStateRef  # 内核状态句柄（独立命名空间）
    complexity_level: str = "L2"  # 复杂度等级，驱动规划策略（L1~L4 先 PlanMemory 匹配；未命中 L1/L2 走固定模板匹配→兜底，L3+ 走 LLM）
```

**输出契约：**

```python
@dataclass
class PlanNodeOutput:
    dag_plan: DagPlan             # 内核域动态 DAG（所有节点 scope="kernel"，经 PlanCompiler 校验）
    plan_metadata: dict[str, Any] # 规划元信息（轮次、置信度、约束清单、planner_source）
```

**约束：**

- Plan 内核只能读写 `state.kernel.*` 命名空间，不能触及 `state.outer.*` 字段；
- Plan 产出的 `DagPlan` 中所有节点 `scope` 必须为 `kernel`；
- Plan 不能直接操作主 Workflow 的 `FlowEdge` / `FlowNode`；
- Plan 产出的 `DagPlan` 需经过 `PlanCompiler.compile()` 四校验（Topology/Capability/Causal/Security）三优化（WaveBalance/Cost/Latency）后才能返回；
- 所有复杂度等级（L1~L4）优先走 PlanMemory 匹配（命中则复用历史 DagPlan 并替换 agent_slug）；未命中时，L1/L2 走固定 DAG 模板匹配（未命中则回退原硬编码模板），L3+ 走 LLM 规划；所有产出的 `DagPlan` 都必须经 `PlanCompiler` 校验。

**外壳读取内核产出的机制（值传递，非直接状态访问）：**

外壳节点（security_gate、execute 等）读取内核产出的 DagPlan **不直接访问 `state.kernel.*`**，而是通过 `plan` 节点的 `PlanNodeOutput.dag_plan` 值传递：

- `plan` 节点产出 `PlanNodeOutput`（含 `dag_plan` 引用 + `plan_metadata`），写入 `state.outer.dag_plan_ref`；
- 外壳后续节点（security_gate、execute）从 `state.outer.dag_plan_ref` 读取 DagPlan；
- 内核状态（`state.kernel.*`）仅用于内核内部的重规划上下文、节点结果、blackboard 等，外壳不直接访问；
- 这样既保证内核状态隔离，又满足外壳节点对 DagPlan 的读取需求。

**PlanCompiler 严格模式：**

`PlanCompiler` 以 `strict_mode=True` 调用（`plan_compiler.py:530` 默认 `False`，需显式设为 `True`），校验失败抛 `PlanCompilationError`，由 `plan` 节点捕获后触发重规划（最多 N 次，遵循震荡抑制）或上交人工，确保不合格的 DagPlan 不进入执行。

**内核状态命名空间隔离：**

```python
class KernelStateRef:
    """内核状态句柄 — 仅暴露内核命名空间的读写接口"""

    def __init__(self, run_id: str, state_store: StateStore):
        self._run_id = run_id
        self._store = state_store
        self._prefix = f"kernel.{run_id}"

    async def get(self, key: str) -> Any:
        return await self._store.get(f"{self._prefix}.{key}")

    async def set(self, key: str, value: Any) -> None:
        await self._store.set(f"{self._prefix}.{key}", value)

    # 不提供对 outer 命名空间的访问方法
```

**落地步骤：**

1. 定义 `KernelStateRef`，持有内核状态的读写接口，前缀 `kernel.{run_id}`；
2. `plan` 节点规划策略（统一入口）：
   - **Step 1（全等级）**：调用 `PlanMemoryRetriever.retrieve(complexity=...)` 匹配历史成功 DagPlan，命中则替换 `agent_slug` 为当前任务指定值，进入 Step 4；
   - **Step 2（L1/L2 未命中）**：增强 `build_plan_from_query`，按 `plan_type` / query 特征匹配预置固定 DAG 模板，命中则使用，进入 Step 4；
   - **Step 3（兜底）**：L1/L2 走原硬编码模板（L1 单节点、L2 两步串行）；L3+ 调用 LLM 规划；
   - 状态读写限制在内核命名空间；
3. 产出 `DagPlan` 后调用 `PlanCompiler.compile()` 校验，校验通过才写入内核状态；
4. 输出 `DagPlan` 时自动标记所有节点 `scope="kernel"`；
5. 校验失败时触发重规划或上交人工（遵循提升点 9 震荡抑制）。

### 4.3 作用域强制：重规划边界校验

**当前主链路现状：**

- `Replanner.replan_on_failure`（`replanner.py:236`）产出的是**新的 `DagPlan`**（直接替换 `current_plan`），而非 `DagPlanPatch`；
- `dag_exec.py:362` `current_plan = plan`，重规划后 `current_plan = new_plan`，无作用域校验；
- `DagPlanPatch` / `DagPlanPatchApplicatorV2`（`patch_applicator.py`）已存在，但主链路重规划未走 Patch 路径。

**本方案改造目标：**

在 `Replanner` 产出新 `DagPlan` 后、替换 `current_plan` 前，增加作用域校验：确保 `scope="outer"` 的骨架节点未被重规划修改、删除或改变依赖关系。

**扩展 `DagNode`（`dag.py:169`）增加 scope 字段：**

```python
@dataclass
class DagNode:
    node_id: str
    agent_slug: str
    scope: Literal["outer", "kernel"] = "kernel"  # 新增，内核节点默认 kernel
    # ... 其余字段不变
```

**`ScopeGuard` 作用域校验器（在 `_execute_dag_with_replan_inner` 中调用）：**

```python
class ScopeViolationError(Exception):
    """作用域违规：重规划试图修改外层节点"""

class ScopeGuard:
    """重规划作用域校验器 — 对比新旧 DagPlan，确保 outer 节点不可变"""

    def __init__(self, audit_logger: AuditLogger):
        self._audit = audit_logger

    async def validate_replan(self, old_plan: DagPlan, new_plan: DagPlan) -> None:
        old_map = {n.node_id: n for n in old_plan.nodes}
        new_map = {n.node_id: n for n in new_plan.nodes}

        # 1. outer 节点不可被删除
        for nid, node in old_map.items():
            if getattr(node, "scope", "kernel") == "outer" and nid not in new_map:
                await self._audit.log(
                    actor_id="kernel",
                    action="scope_violation_remove",
                    resource_type="dag_node",
                    resource_id=nid,
                    is_security_event=True,
                )
                raise ScopeViolationError(f"重规划试图删除外层节点 {nid}")

        # 2. outer 节点不可被修改（agent_slug / depends_on 等关键字段）
        for nid, old_node in old_map.items():
            if getattr(old_node, "scope", "kernel") != "outer":
                continue
            new_node = new_map.get(nid)
            if new_node is None:
                continue
            if new_node.agent_slug != old_node.agent_slug:
                raise ScopeViolationError(
                    f"重规划试图修改外层节点 {nid} 的 agent_slug: "
                    f"{old_node.agent_slug} -> {new_node.agent_slug}"
                )
            if list(new_node.depends_on) != list(old_node.depends_on):
                raise ScopeViolationError(
                    f"重规划试图修改外层节点 {nid} 的 depends_on"
                )

        # 3. outer 节点的依赖边不可被改变
        old_outer_ids = {nid for nid, n in old_map.items()
                         if getattr(n, "scope", "kernel") == "outer"}
        old_edges = self._collect_edges(old_plan)
        new_edges = self._collect_edges(new_plan)
        for edge in old_edges:
            from_id, to_id = edge
            if from_id in old_outer_ids or to_id in old_outer_ids:
                if edge not in new_edges:
                    raise ScopeViolationError(
                        f"重规划试图删除关联外层节点的边 {from_id}->{to_id}"
                    )
```

**接入位置（`dag_exec.py` `_execute_dag_with_replan_inner`）：**

```python
# 重规划返回新 DagPlan 后
new_plan, strategy = await _try_replanner_v2(...)
if new_plan is not None:
    # 作用域校验：确保 outer 节点未被修改
    await scope_guard.validate_replan(current_plan, new_plan)
    # 重规划风险复审：确保新计划未引入未审批的高风险节点
    await risk_review.validate_replan(current_plan, new_plan, approved_risk_level)
    current_plan = new_plan  # 校验通过才替换
```

**重规划风险复审（执行中途安全控制）：**

security_gate（风险分级）与 approval（人工审批）在 execute **之前**已完成。重规划后的新 DagPlan 可能引入比原计划更高风险的节点，ScopeGuard 只校验 outer 节点不可变，**不校验风险等级是否升级**。因此在 `_execute_dag_with_replan_inner` 中增加重规划风险复审：

- 对比新旧 DagPlan 的节点风险等级（复用 `get_risk_governance_engine().assess_task()`）；
- 若新计划包含原计划未审批的 HIGH/CRITICAL 节点，暂停执行并上交人工审批；
- 或在 approval 时授予"重规划风险预算"（如允许 MEDIUM 及以下自动重规划，HIGH+ 需复审）；
- 复审写入 `AuditLogger`（`is_security_event=True`）。

**ScopeGuard 校验范围说明：**

- Plan 产出的 DagPlan 顶层节点全部 `scope="kernel"`，因此 ScopeGuard 对主 DagPlan 顶层校验主要起防御性作用（防止异常产出 outer 节点）；
- ScopeGuard 的**主要校验场景**是子流程（SUBFLOW）内部的 outer 骨架节点：当 DagPlan 包含 SubflowNode 时，子流程内部有 scope=outer 的骨架节点，重规划若修改/删除子流程内部骨架应被拦截；
- 校验范围：**主 DagPlan 顶层 + SubflowNode 展开后的子流程节点**（递归校验），确保所有 scope=outer 节点在重规划中不可变。

**落地步骤：**

1. `DagNode` 增加 `scope` 字段，默认 `"kernel"`；
2. 新增 `ScopeGuard`，封装新旧 `DagPlan` 对比 + 作用域校验 + 审计（校验范围：主 DagPlan 顶层 + SubflowNode 展开后的子流程节点）；
3. 新增 `ScopeViolationError` 异常；
4. 新增重规划风险复审逻辑：对比新旧 DagPlan 节点风险等级，HIGH/CRITICAL 升级需上交人工；
5. 在 `_execute_dag_with_replan_inner` 中，`Replanner` 产出新 `DagPlan` 后依次调用 `ScopeGuard.validate_replan()` + 风险复审；
6. 校验通过才替换 `current_plan`，违反时抛异常并写入 `AuditLogger`（`is_security_event=True`）；
7. 可选演进：后续可将 `Replanner` 产物从"全新 `DagPlan`"改为"`DagPlanPatch`"，复用 `DagPlanPatchApplicatorV2`，但当前阶段保持 `DagPlan` 替换 + `ScopeGuard` 校验，改动最小。

### 4.4 子 Workflow（SOP 模板）调用

**当前主链路现状：**

- `FlowNodeType`（`flow.py:11`）无 `SUBFLOW` 类型，Plan 只能产出 `DagNode`，无法调用固定 SOP 模板；
- `FlowRepositoryPort`（`flow_repository.py:7`）已有 `save` / `get` / `list_all` 接口，但仅有 `InMemoryFlowRepository` 实现，无 PG 持久化。

扩展 `FlowNodeType.SUBFLOW`，允许 Plan 内核调用固定子流程模板。

**`SubflowNode` 定义（继承 `DagNode`）：**

```python
@dataclass
class SubflowNode(DagNode):
    """子流程节点 — Plan 内核可调用的 SOP 固定 DAG 模板"""
    subflow_id: str                          # 指向 SOP 模板库中的 FlowDefinition
    input_mapping: dict[str, str] = field(default_factory=dict)  # 内核状态 → 子流程输入
    output_key: str = ""                     # 子流程输出 → 内核状态
    scope: str = "kernel"                    # 子流程调用节点属于内核域
    nested_depth: int = 0                    # 当前嵌套深度
```

**执行语义：**

1. 主链路执行器 `_execute_dag_waves`（`dag_exec.py:75`）遇到 `SUBFLOW` 节点时，从 `FlowRepositoryPort.get(subflow_id)` 加载 SOP 模板；
2. 子 Workflow 作为独立 run 执行，事件带上 `parent_run_id`；
3. 子流程内部骨架节点 `scope="outer"`，不可被子流程内的 Plan 修改；
4. 子 Workflow 完成后，输出按 `output_key` 写回内核状态；
5. 子流程内同样可嵌套 `SUBFLOW`，但嵌套深度受限。

> **说明**：当前主链路执行器是 `dag_exec.py` 的 `_execute_dag_waves`（按 wave 并行 + `run_dag_node` 执行单节点），而非 `DagExecutorV2`。`DagExecutorV2` 代码已存在但未接入主链路。SUBFLOW 分支应加在 `_execute_dag_waves` 的单节点执行路径中（`run_dag_node` 入口处判断节点类型），后续若切换到 `DagExecutorV2` 再迁移。

**嵌套深度与循环检测：**

```python
MAX_SUBFLOW_NESTING_DEPTH = 3  # 最大嵌套深度

class SubflowDepthExceededError(Exception):
    """子流程嵌套深度超限"""

class SubflowCycleError(Exception):
    """子流程循环调用"""

def validate_subflow_chain(subflow_id: str, visited: list[str], depth: int) -> None:
    if depth > MAX_SUBFLOW_NESTING_DEPTH:
        raise SubflowDepthExceededError(
            f"子流程嵌套深度 {depth} 超过上限 {MAX_SUBFLOW_NESTING_DEPTH}"
        )
    if subflow_id in visited:
        cycle = " → ".join(visited + [subflow_id])
        raise SubflowCycleError(f"检测到子流程循环调用: {cycle}")
```

**SOP 模板库：**

- 复用 `FlowRepositoryPort`（`flow_repository.py:7`）的 `save` / `get` / `list_all` 存储 SOP 模板；
- 模板节点 `scope="outer"`（子流程内部骨架不可变）；
- 模板版本化：`FlowDefinition.version` 字段支持多版本共存；
- 内置 SOP 模板：`order_sop`（订单）、`leave_sop`（请假）、`schedule_sop`（调度）等。

**落地步骤：**

1. 扩展 `FlowNodeType` 增加 `SUBFLOW`；
2. 定义 `SubflowNode`，继承 `DagNode`，增加 `subflow_id` / `input_mapping` / `output_key` / `nested_depth`；
3. 在 `_execute_dag_waves` 的单节点执行路径（`run_dag_node` 入口）增加 `SUBFLOW` 分支，递归执行子 `FlowDefinition`；
4. 增加嵌套深度上限（默认 3 层）与循环调用检测；
5. SOP 模板通过 `FlowRepositoryPort` 持久化，支持版本化；
6. 子流程事件带 `parent_run_id`，操作台可展开查看。

### 4.5 SLA 计时节点（主 Workflow 一等公民）

主 Workflow 增加 `sla_monitor` **后台守护节点**（`is_guardian=True`），收敛散落的超时逻辑。sla_monitor 不在主链路 edges 中，而是在 trigger 节点启动时创建后台定时任务，全程计时。

**当前主链路现状：**

- 超时逻辑散落在 `HITLApprovalService.timeout_at` 与 scheduler 中，非主 Workflow 一等节点；
- 主链路 `run_executor.execute_run` 无统一 SLA 计时与超时降级机制。

**职责：**

- 在 trigger 节点启动时创建后台定时任务，接收 `sla_deadline`；
- 全程定时检查，超时发 `wf.{run_id}.sla.timeout` 事件，向当前执行节点发中断信号；
- 超时触发降级（跳转到 `closure`）或终止；
- closure 节点负责停止 sla_monitor 守护任务；
- 记录 SLA 命中指标到 `AuditLogger`。

**实现（后台守护模式）：**

```python
@dataclass
class SlaConfig:
    deadline: float | None = None          # 绝对截止时间戳
    timeout_seconds: int | None = None     # 相对超时秒数
    on_timeout: Literal["degrade", "terminate"] = "degrade"

class SlaMonitor:
    """SLA 后台守护 — 在 trigger 时启动，closure 时停止"""

    def __init__(self, run_id: str, sla_config: SlaConfig):
        self._run_id = run_id
        self._config = sla_config
        self._task: asyncio.Task | None = None
        self._expired = False

    async def start(self) -> None:
        if not self._config.deadline:
            return
        self._task = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()

    async def _watch(self) -> None:
        while not self._expired:
            if time.time() > self._config.deadline:
                self._expired = True
                await event_bus.publish(
                    self._run_id, "wf.sla.timeout",
                    {"deadline": self._config.deadline, "action": self._config.on_timeout}
                )
                await audit_logger.log(
                    actor_id="system", action="sla_timeout",
                    resource_type="run", resource_id=self._run_id,
                    metadata={"on_timeout": self._config.on_timeout},
                    is_security_event=False,
                )
                # 向当前执行节点发中断信号，run_executor 捕获后跳转 closure
                await run_executor.interrupt(self._run_id, reason="sla_timeout")
                return
            await asyncio.sleep(1.0)  # 每秒检查一次
```

**与现有 `HITLApprovalService` 超时收敛：**

- 将 `ApprovalRequest.timeout_at`（`hitl_service.py:29`）的超时判断从审批服务内部移出，统一由 `sla_monitor` 守护管理；
- 审批超时不再由 `HITLApprovalService.is_expired()` 独立判断，而是由 `sla_monitor` 统一调度；
- `HITLApprovalService` 专注于审批请求的生命周期管理（pending/approved/rejected/cancelled）。

**落地步骤：**

1. 新增 `SlaConfig` 数据类（deadline / timeout_seconds / on_timeout）；
2. 新增 `SlaMonitor` 守护类，trigger 节点调用 `start()` 创建后台定时任务，closure 节点调用 `stop()` 停止；
3. 将 `HITLApprovalService.timeout_at` 的超时判断收敛到 `SlaMonitor`；
4. 超时时通过事件总线通知操作台，调用 `run_executor.interrupt()` 向当前执行节点发中断信号并跳转 `closure`；
5. SLA 命中指标写入 `AuditLogger`。

### 4.6 审批节点与安全门禁解耦

**当前主链路现状：**

- 主链路（`run_executor.execute_run`）的安全门禁是 `security_gateway.verify_four_layer_gate()`（`run_executor.py:75`）函数调用，做四层门禁校验（身份/权限/配额/风控），通过后直接进入规划执行；
- `security_gate.py` 的 LangGraph 子图（含 `human_review_node` + `interrupt`）是在 `unified_orchestrator.py:835` 中被调用的，**非主链路**；
- 主链路的人工审批散落在 `HITLApprovalService` 中，与安全门禁无显式解耦。

**本方案改造目标：**

将风险判定（security_gate）与人工审批（approval）拆分为两个独立外壳节点。security_gate 仅判风险等级，approval 负责人工闭环。

当前 HITL 嵌在 `security_gate` 内（`security_gate.py:9` 直接 import interrupt）。拆分为两个独立节点。

**四层门禁与风险分级的职责分工：**

外壳层有两类安全控制，分属不同阶段，职责不重叠：

| 安全控制 | 触发节点 | 输入 | 输出 | 职责 |
|---------|---------|------|------|------|
| 四层门禁 `verify_four_layer_gate()` | **trigger** | uid, project_id, thread_id, run_id | passed / blocked | 校验用户身份/权限/配额/风控，与 DagPlan 无关，是 run 级别的准入控制 |
| 风险分级 security_gate 节点 | **plan 之后** | DagPlan | risk_level (LOW/MEDIUM/HIGH/CRITICAL) | 基于 DagPlan 内容评估任务风险等级，驱动审批策略 |

- 四层门禁在 **trigger 节点**执行（复用 `run_executor.py:75` 现有调用），是 run 准入的第一道关卡；
- security_gate 节点在 **plan 之后**执行，基于内核产出的 DagPlan 内容做风险分级，驱动 approval 节点的审批策略；
- 两者互补：四层门禁管"谁能执行"，风险分级管"执行内容是否需要审批"。

**security_gate 节点（仅判风险）：**

- 输入：`dag_plan_ref`（内核 DagPlan 引用）
- 输出：`risk_level: LOW | MEDIUM | HIGH | CRITICAL`
- 复用现有风险检测逻辑（`_DEFAULT_DANGEROUS_TASK_PATTERNS`、`_DEFAULT_HIGH_RISK_ACTIONS`）
- 不做 interrupt，不直接等待人工

```python
async def security_gate_node(state: dict) -> dict:
    dag_plan = state["kernel"]["dag_plan"]
    risk_engine = get_risk_governance_engine()

    # 逐节点风险检测
    risk_levels = []
    for node in dag_plan.nodes:
        risk = risk_engine.assess_task(node.description, node.agent_slug)
        risk_levels.append({"node_id": node.node_id, "risk": risk})

    max_risk = max(r["risk"].level for r in risk_levels)
    return {"risk_level": max_risk.name, "risk_levels": risk_levels}
```

**approval 节点（闭环人工审批）：**

- 输入：`risk_level`
- 审批策略矩阵：

| risk_level | 策略 | 是否阻塞 | 复用 HITLApprovalService |
|------------|------|:--------:|:------------------------:|
| LOW | 自动通过 | 否 | 否 |
| MEDIUM | 异步通知 | 否 | 否（仅通知） |
| HIGH | 阻塞等待人工审批 | 是 | 是 |
| CRITICAL | 阻塞 + 多级审批 | 是 | 是（多级） |

- 输出：`approval_result: approved | rejected | timeout`

```python
async def approval_node(state: dict) -> dict:
    risk_level = state["risk_level"]
    run_id = state["run_id"]

    if risk_level == "LOW":
        return {"approval_result": "approved", "approval_auto": True}

    if risk_level == "MEDIUM":
        # 异步通知，不阻塞
        await notify_stakeholders(run_id, risk_level)
        return {"approval_result": "approved", "approval_notified": True}

    # HIGH / CRITICAL：阻塞等待人工审批
    hitl = HITLApprovalService()
    request = hitl.create_request(
        run_id=run_id, step_id="approval",
        tool_name="workflow_approval", tool_args={},
        risk_level=risk_level, reason="高风险任务需人工审批",
    )
    result = await hitl.wait_for_approval(request.request_id)

    return {"approval_result": result.status.value, "approval_request_id": request.request_id}
```

**落地步骤：**

1. 重构 `security_gate`，移除 `human_review_node` 中的 `interrupt` 调用，仅产出 `risk_level`；
2. 新增 `approval_node`，封装 `HITLApprovalService` 的 pending/approved/rejected/timeout 闭环；
3. approval 节点通过 LangGraph `interrupt` 实现阻塞等待（HIGH/CRITICAL）；
4. 审批结果驱动主 Workflow 边路由（approved → execute，rejected/timeout → closure）；
5. 未评级默认 `CRITICAL`，确保高危任务不漏审。

### 4.7 事件命名空间隔离 + 操作台聚合

**当前主链路现状：**

- `EventBusPort` 未分层，外壳与内核事件共用 `run_id`，操作台无法区分进度来源；
- 子流程事件无 `parent_run_id` 关联，无法追溯归属。

**事件命名空间约定：**

| 命名空间 | 格式 | 发布方 | 示例 |
|---------|------|--------|------|
| 主 Workflow | `wf.{run_id}.{event_type}` | 外壳节点 | `wf.run_123.sla.timeout` |
| 内核 | `kernel.{run_id}.{event_type}` | Plan 内核 | `kernel.run_123.plan.completed` |
| 子流程 | `wf.{parent_run_id}.subflow.{subflow_run_id}.{event_type}` | 子流程 | `wf.run_123.subflow.sf_456.node.completed` |

**现有 `EventBusPort` 扩展（`event_bus.py:21`）：**

```python
@runtime_checkable
class EventBusPort(Protocol):
    async def publish(self, run_id: str, event_type: str, payload: dict,
                      *, thread_id: str | None = None,
                      namespace: str = "wf") -> None: ...
    # namespace 参数：wf / kernel / subflow
```

**操作台聚合视图：**

- **外壳视图**：展示主 Workflow 各节点状态（trigger → plan → security_gate → approval → execute → sla → closure）与 SLA 倒计时；
- **内核视图**：展示动态 `DagPlan` 的拓扑（waves）与各节点执行进度、执行模式；
- **子流程视图**：可展开查看嵌套子 Workflow 的执行状态。

**落地步骤：**

1. 在 `EventBusPort.publish` 增加 `namespace` 参数，默认 `"wf"`；
2. 发布端按命名空间前缀统一格式化 event_type；
3. 操作台查询接口按 `run_id` 聚合 wf + kernel 两类事件；
4. 增加子流程事件的 `parent_run_id` 关联，支持嵌套展开。

### 4.8 合规闭环节点

**当前主链路现状：**

- 主链路 `run_executor.execute_run` 无统一闭环节点，审计/脱敏/资源释放散落在各执行步骤末尾；
- `AuditLogger`（`audit_logger.py`）已存在但未在主链路末端集中调用。

主 Workflow 末端 `closure` 节点形成合规闭环。

**职责：**

1. **审计落库**：全链路决策与执行日志写入 `AuditLogger`，`chain_hash` 哈希防篡改（`audit_logger.py:27`）；
2. **敏感数据清理**：PII、密钥、业务机密按留存策略脱敏或删除；
3. **资源释放**：Agent 线程、Sandbox、临时状态清理；
4. **合规校验**：检查是否满足合规策略（审批记录完整、敏感操作已脱敏、SLA 未超时等）。

**实现：**

```python
async def closure_node(state: dict) -> dict:
    run_id = state["run_id"]
    audit = AuditLogger()

    # 1. 审计落库（哈希链）
    await audit.log(
        actor_id="system", action="run_completed",
        resource_type="run", resource_id=run_id,
        before_json={"status": "running"}, after_json={"status": "completed"},
        metadata={"final_state_summary": summarize(state)},
    )

    # 2. 敏感数据清理
    await data_retention.cleanup_sensitive_data(run_id)

    # 3. 资源释放
    await resource_manager.release_run_resources(run_id)

    # 4. 合规校验
    compliance = await compliance_checker.check(run_id, state)
    if not compliance.passed:
        await audit.log(
            actor_id="system", action="compliance_violation",
            resource_type="run", resource_id=run_id,
            metadata={"violations": compliance.violations},
            is_security_event=True,
        )
        return {"compliance_status": "non_compliant",
                "compliance_violations": compliance.violations}

    return {"compliance_status": "compliant"}
```

**落地步骤：**

1. 新增 `closure_node`，编排审计、脱敏、释放、校验四步；
2. 复用 `AuditLogger`（哈希链防篡改）与 `data_retention` 模块；
3. 合规校验失败时标记 run 为 `non_compliant` 并告警；
4. 合规校验规则可配置（审批记录完整性、敏感操作脱敏、SLA 合规等）。

### 4.9 Workflow 可视化配置 + PG 持久化 + 运行时动态加载

主 Workflow 外壳与 SOP 子流程均为固定 DAG（`scope="outer"`），需支持可视化编排、持久化到 PostgreSQL、运行时按版本动态加载，避免重启服务。

#### 4.9.1 现状

| 项 | 现状 | 问题 |
|----|------|------|
| 存储 | `flows.py:40` 用进程内 `_flow_instances: dict` 保存 FlowDefinition | 进程重启丢失，多实例不共享 |
| Repository | `FlowRepositoryPort`（`flow_repository.py:7`）只有 `InMemoryFlowRepository` 实现 | 无 PG 实现，无法持久化 |
| 表 | `models.py` 无 `flow_definitions` 表 | 无数据库 schema |
| 节点类型 | `FlowNodeType`（`flow.py:11`）仅 START/END/AGENT/CODE/CONDITION/PARALLEL/LOOP | 缺 PLAN/SECURITY_GATE/APPROVAL/EXECUTE/SLA/CLOSURE/SUBFLOW，缺 `scope` 字段 |
| 前端 | `dag_canvas.py` 仅提供运行时 DAG 只读视图 | 无可视化编排/编辑能力 |
| 加载 | `run_flow` 从内存 dict 取 FlowDefinition | 不支持版本化、热更新 |

#### 4.9.2 PG 持久化层

**表设计**（新增 `flow_definitions` 表，遵循现有 `models.py` 约定：`Base` + `JSONB` + `utc_now`）：

```python
# infrastructure/postgres/models.py 新增
class FlowDefinitionModel(Base):
    __tablename__ = "flow_definitions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    flow_id = Column(String(128), nullable=False, index=True)
    version = Column(String(32), nullable=False, default="1.0.0")
    name = Column(String(256), nullable=False)
    description = Column(Text, nullable=True)
    start_node_id = Column(String(128), nullable=False, default="start")
    end_node_id = Column(String(128), nullable=False, default="end")
    nodes = Column(JSONB, nullable=False, default=list)      # [FlowNode, ...]
    edges = Column(JSONB, nullable=False, default=list)      # [FlowEdge, ...]
    metadata = Column(JSONB, nullable=False, default=dict)
    scope = Column(String(16), nullable=False, default="outer")  # outer / kernel
    status = Column(String(16), nullable=False, default="draft") # draft / published / archived
    is_active = Column(Boolean, default=True, nullable=False, server_default="true")
    is_deleted = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("flow_id", "version", name="uq_flow_definitions_id_version"),
        Index("ix_flow_definitions_flow_id_deleted", "flow_id", "is_deleted"),
    )
```

**`PostgresFlowRepository`**（实现 `FlowRepositoryPort`，复用 `flow_to_dict` / `dict_to_flow`，参考 `run_repository.py` 的 `db_manager.session()` 模式）：

```python
# infrastructure/postgres/flow_repository.py 新增（替换当前 InMemoryFlowRepository）
class PostgresFlowRepository:
    def __init__(self) -> None:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        self._db = db_manager

    async def save(self, flow: dict) -> None:
        from sqlalchemy import select
        fid, version = flow["flow_id"], flow.get("version", "1.0.0")
        async with self._db.session() as db:
            result = await db.execute(
                select(FlowDefinitionModel).where(
                    FlowDefinitionModel.flow_id == fid,
                    FlowDefinitionModel.version == version,
                )
            )
            existing = result.scalar_one_or_none()
            if existing:
                existing.name = flow["name"]
                existing.nodes = flow["nodes"]
                existing.edges = flow["edges"]
                existing.metadata = flow.get("metadata", {})
                existing.scope = flow.get("scope", "outer")
            else:
                db.add(FlowDefinitionModel(
                    flow_id=fid, version=version, name=flow["name"],
                    description=flow.get("description", ""),
                    start_node_id=flow.get("start_node_id", "start"),
                    end_node_id=flow.get("end_node_id", "end"),
                    nodes=flow["nodes"], edges=flow["edges"],
                    metadata=flow.get("metadata", {}),
                    scope=flow.get("scope", "outer"),
                ))
            await db.commit()

    async def get(self, flow_id: str, version: str | None = None) -> dict | None:
        from sqlalchemy import select
        async with self._db.read_session() as db:
            stmt = select(FlowDefinitionModel).where(
                FlowDefinitionModel.flow_id == flow_id,
                FlowDefinitionModel.is_deleted.is_(False),
            )
            if version:
                stmt = stmt.where(FlowDefinitionModel.version == version)
            else:
                stmt = stmt.where(FlowDefinitionModel.status == "published")
            result = await db.execute(stmt.order_by(FlowDefinitionModel.version.desc()))
            row = result.scalar_one_or_none()
            if not row:
                return None
            return {
                "flow_id": row.flow_id, "name": row.name,
                "description": row.description, "version": row.version,
                "start_node_id": row.start_node_id, "end_node_id": row.end_node_id,
                "nodes": row.nodes, "edges": row.edges,
                "metadata": row.metadata, "scope": row.scope,
                "status": row.status,
            }

    async def delete(self, flow_id: str, version: str | None = None) -> bool: ...
    async def list_all(self) -> list[dict]: ...
```

**迁移脚本**（Alembic，参考 `b3c4d5e6f7g8_v23_unified_config_jsonb_object.py` 格式）：

```python
# migrations/versions/v24_flow_definitions_table.py
revision = "v24_flow_definitions_table"
down_revision = "v23_unified_config_jsonb_object"

def upgrade() -> None:
    op.create_table(
        "flow_definitions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("flow_id", sa.String(128), nullable=False),
        sa.Column("version", sa.String(32), nullable=False, server_default="1.0.0"),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("start_node_id", sa.String(128), nullable=False, server_default="start"),
        sa.Column("end_node_id", sa.String(128), nullable=False, server_default="end"),
        sa.Column("nodes", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=text("'[]'::jsonb")),
        sa.Column("edges", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=text("'[]'::jsonb")),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=text("'{}'::jsonb")),
        sa.Column("scope", sa.String(16), nullable=False, server_default="outer"),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=text("true")),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("flow_id", "version", name="uq_flow_definitions_id_version"),
    )
    op.create_index("ix_flow_definitions_flow_id_deleted", "flow_definitions", ["flow_id", "is_deleted"])

def downgrade() -> None:
    op.drop_index("ix_flow_definitions_flow_id_deleted", table_name="flow_definitions")
    op.drop_table("flow_definitions")
```

#### 4.9.3 API 层改造

`flows.py` 现有 CRUD 端点（`POST /flows`、`GET /flows`、`PUT /flows/{flow_id}`、`DELETE /flows/{flow_id}`、`POST /flows/{flow_id}/run`）改用 `PostgresFlowRepository`，替换内存 `_flow_instances`。

**改造要点：**

1. **存储切换**：`create_flow` / `update_flow` / `list_flows` / `get_flow` / `delete_flow` / `run_flow` 全部从 `PostgresFlowRepository` 读写；
2. **保存前校验**：调用 `FlowDefinition.validate()`（`flow.py:79`），校验失败返回 400 + 错误列表；
3. **版本管理**：`version` 遵循 semver，`POST /flows` 同 `flow_id` + `version` 时更新而非重复插入；新增 `GET /flows/{flow_id}/versions` 列出所有版本；
4. **发布状态**：新增 `POST /flows/{flow_id}/publish` 将指定版本 `status` 从 `draft` 改为 `published`；运行时只加载 `published` 版本；
5. **scope 标记**：主 Workflow 外壳 `scope="outer"`，SOP 子流程模板也为 `scope="outer"`，内核 `DagPlan` 不进此表；
6. **依赖注入**：通过 `application/deps.py` 提供 `flow_repository` 单例，与 `event_bus` 等现有 deps 一致。

```python
# server/routers/flows.py 改造示例
from agentportcore.engine.application.deps import flow_repository

@router.post("/flows", response_model=FlowCreateResponse)
async def create_flow(req: FlowCreateRequest) -> FlowCreateResponse:
    flow_dict = req.model_dump()
    await flow_repository.save(flow_dict)
    errors = FlowDefinition(**...).validate()
    return FlowCreateResponse(flow_id=req.flow_id, version=req.version,
                              created=not errors, validation_errors=errors)

@router.post("/flows/{flow_id}/publish")
async def publish_flow(flow_id: str, version: str):
    await flow_repository.publish(flow_id, version)
    return {"published": True, "flow_id": flow_id, "version": version}
```

#### 4.9.4 前端可视化配置

复用 `dag_canvas.py` 已有的 G6 可视化基础，新增 **Workflow Designer** 组件，支持拖拽编排固定 DAG。

**画布能力：**

| 能力 | 说明 |
|------|------|
| 节点面板 | 左侧列出所有 `FlowNodeType`（含 PLAN/SECURITY_GATE/APPROVAL/EXECUTE/SLA/CLOSURE/SUBFLOW/AGENT/CODE/CONDITION/PARALLEL/LOOP），拖拽到画布 |
| 连线 | 从节点输出端口拖到下一节点输入端口，生成 `FlowEdge`；支持 `condition` 条件表达式配置 |
| 属性面板 | 选中节点后右侧配置 `agent_slug`、`condition_expr`、`max_iterations`、`parallel_node_ids`、`metadata` 等 |
| scope 标记 | 主 Workflow 外壳节点默认 `scope="outer"`（灰色锁图标），不可被内核修改 |
| 校验 | 实时调用 `FlowDefinition.validate()` 校验拓扑（无环、START/END 存在、边端点合法），错误高亮 |
| 保存/发布 | 保存为 `draft`，发布为 `published`；版本历史可切换 |
| 导入/导出 | 支持 JSON 导入导出 `FlowDefinition` |

**数据契约**（前端 ↔ 后端）：

```
GET    /api/flows                     列表（flow_id, name, version, status, node_count）
GET    /api/flows/{flow_id}?version=  详情（nodes, edges, metadata）
POST   /api/flows                     创建（draft）
PUT    /api/flows/{flow_id}           更新
POST   /api/flows/{flow_id}/publish   发布
DELETE /api/flows/{flow_id}           删除
GET    /api/flows/{flow_id}/versions  版本列表
POST   /api/flows/{flow_id}/run       运行（仅 published 版本）
```

**复用关系：**
- 可视化引擎复用 `dag_canvas.py` 的 G6 渲染模式；
- 节点 schema 复用 `server/schemas/flow_schemas.py` 的 `FlowNodeSchema` / `FlowEdgeSchema`；
- 校验复用 `FlowDefinition.validate()`。

#### 4.9.5 运行时动态加载

新增 `FlowLoader` 服务，运行时从 PG 按 `flow_id` + `version` 动态加载 `FlowDefinition`，支持缓存与热更新。

**实现：**

```python
# application/services/flow_loader.py
from functools import lru_cache
from agentportcore.engine.application.deps import flow_repository
from agentportcore.engine.domain.entities.flow import FlowDefinition

class FlowLoader:
    """从 PG 动态加载 FlowDefinition，带 LRU 缓存 + 版本失效。"""

    def __init__(self, maxsize: int = 256) -> None:
        self._cache: dict[tuple[str, str | None], FlowDefinition] = {}
        self._maxsize = maxsize

    async def load(self, flow_id: str, version: str | None = None) -> FlowDefinition:
        key = (flow_id, version)
        if key in self._cache:
            return self._cache[key]
        data = await flow_repository.get(flow_id, version)
        if data is None:
            raise ValueError(f"flow {flow_id}@{version} not found or not published")
        flow = dict_to_flow(data)
        if len(self._cache) >= self._maxsize:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = flow
        return flow

    def invalidate(self, flow_id: str, version: str | None = None) -> None:
        """保存/发布后调用，清除缓存实现热更新。"""
        if version:
            self._cache.pop((flow_id, version), None)
        else:
            for k in list(self._cache):
                if k[0] == flow_id:
                    self._cache.pop(k)

flow_loader = FlowLoader()
```

**接入点：**

1. **主 Workflow 外壳**：`MainWorkflowBuilder` 启动时通过 `flow_loader.load("main_workflow")` 加载外壳骨架（默认 `published` 最新版本），替换硬编码骨架；
2. **SOP 子流程**：`SubflowNode` 执行时通过 `flow_loader.load(subflow_id)` 拉起子流程；
3. **热更新**：`flows.py` 的 `create_flow` / `update_flow` / `publish_flow` 完成后调用 `flow_loader.invalidate(flow_id, version)`，下次运行即加载新版本，无需重启；
4. **缓存策略**：LRU（默认 256）+ 显式失效，不依赖 TTL（避免运行中版本抖动）；
5. **版本锁定**：运行中的 Run 锁定启动时加载的版本，不因发布新版本而改变正在执行的流程。

#### 4.9.6 落地步骤

1. `models.py` 新增 `FlowDefinitionModel`，编写 Alembic 迁移 `v24_flow_definitions_table`；
2. `flow_repository.py` 用 `PostgresFlowRepository` 替换 `InMemoryFlowRepository`，保持 `FlowRepositoryPort` 契约不变；
3. `flows.py` 改造为读写 PG，新增 `publish` / `versions` 端点，保存前调用 `FlowDefinition.validate()`；
4. 新增 `FlowLoader`，主 Workflow 与 SubflowNode 均通过它加载；
5. 前端新增 Workflow Designer（G6），对接上述 API，支持拖拽/连线/属性配置/校验/发布；
6. 主 Workflow 外壳默认模板（trigger→plan→security_gate→approval→execute→closure→end，sla_monitor 为守护节点）作为内置 SOP 初始化入库。

---

## 五、提升点清单

| # | 提升点 | 维度 | 现状 | 收益 |
|:-:|--------|------|------|------|
| 1 | 主 Workflow 外壳用 `FlowDefinition` 实体化，替换单张 LangGraph 主流程 | 架构清晰 | `unified_orchestrator` 仍是单一 `StateGraph`，`FlowDefinition` 已存在但未作外壳 | 确定性骨架可审计、可版本化 |
| 2 | 重规划作用域校验：`ScopeGuard` 对比新旧 DagPlan，越界修改 outer 骨架即拒绝 | 安全/边界 | `Replanner` 产出新 DagPlan 直接替换 `current_plan`，无作用域校验 | 落实"Plan 不能改外层骨架" |
| 3 | 新增 `FlowNodeType.SUBFLOW`，Plan 可调用 SOP 模板 | 复杂问题处理 | Plan 只能产出 `DagNode`，无 SUBFLOW | 标准化 SOP 复用，减少重复规划 |
| 4 | 主 Workflow 增加 `sla_monitor` 后台守护节点（is_guardian=True），全程计时收敛散落超时逻辑 | 生产就绪 | 超时仅在 `HITLApprovalService.timeout_at` 与 scheduler 中 | SLA 可观测、超时可降级（含执行期间） |
| 5 | `security_gate` 与审批节点解耦：gate 只判风险，审批节点闭环 | 安全/清晰 | `security_gate.py:9` 直接 import interrupt，把人工等待写死在 gate 内 | 风险判定与人工流程解耦，审批策略可配置 |
| 6 | 规划节点明确输入输出契约 + 内核状态命名空间隔离 | 架构清晰 | `OrchestratorState` 平铺所有字段，内核可读写外壳字段 | 内核与外壳状态不串扰 |
| 7 | 事件总线命名空间隔离（wf / kernel）+ 操作台按 run_id 聚合 | 可观测 | `EventBusPort` 未分层，事件共用 run_id | 人工操作台能同时看外壳进度和内核 DAG |
| 8 | 主 Workflow 末端增加 `closure` 合规闭环节点 | 安全合规 | 无统一闭环节点，审计/脱敏/释放散落 | 审计、脱敏、释放形成闭环 |
| 9 | 重规划震荡抑制：同阶段重规划≥3 次自动上交人工 | 动态适应 | `Replanner` 有 S1-S6 策略但无震荡熔断 | 降低重规划震荡率 |
| 10 | 子 Workflow 嵌套深度上限 + 循环调用检测 | 安全 | 当前无 SUBFLOW，暂无此问题 | 防止 SOP 递归死循环 |
| 11 | 固定 DAG（主外壳 + SOP）可视化配置 + PG 持久化 + 运行时动态加载 | 可运维/可扩展 | `flows.py:40` 仅内存存储，无 PG 表，无可视化编排，重启丢失 | 流程可版本化、可热更新、多实例共享 |

### 已具备、直接复用的构件

| 构件 | 位置 | 复用方式 |
|------|------|---------|
| `FlowDefinition` / `FlowNode` / `FlowEdge` | `domain/entities/flow.py` | 主 Workflow 外壳实体化 |
| `DagPlan` / `DagNode` / `DagPlanPatch` | `domain/entities/dag.py` | 内核动态规划产物；重规划当前用 `ScopeGuard` 对比新旧 DagPlan，`DagPlanPatch` 为可选演进 |
| `HITLApprovalService` | `application/use_cases/hitl_service.py` | 审批闭环（pending/approved/rejected/timeout/cancelled） |
| `EventBusPort` | `domain/ports/event_bus.py` | 事件总线，增加命名空间分层 |
| `AuditLogger` | `infrastructure/audit/audit_logger.py` | 哈希链审计（`chain_hash`） |
| `FlowRepositoryPort` | `domain/ports/flow_repository.py` | SOP 模板持久化（save/get/list_all），当前仅有 `InMemoryFlowRepository`，需补 `PostgresFlowRepository` |
| `flows.py` Router | `server/routers/flows.py` | Flow CRUD API，需从内存切换到 PG |
| `dag_canvas.py` Router | `server/routers/dag_canvas.py` | G6 DAG 可视化，复用其渲染模式做 Workflow Designer |
| `FlowNodeSchema` / `FlowEdgeSchema` | `server/schemas/flow_schemas.py` | 前端节点/边数据契约 |
| `Replanner` | `domain/dynamic/services/replanner.py` | S1-S6 重规划策略（当前产出新 `DagPlan`，需在输出后加作用域校验） |
| `build_plan_from_query` | `application/use_cases/dag_plan.py` | 主链路规划入口（当前纯模板 L1~L4，需增强接入 LLM + PlanCompiler） |
| `PlanMemoryRetriever` | `config_loader/plan_memory.py` | 全等级（L1~L4）模板匹配数据源（PG Hybrid Search，已支持 `complexity` 过滤，返回 `plan_json`/`success_rate`/`final_score`） |
| `PlanMemory.store` | `domain/dynamic/services/plan_memory.py` + `run_executor.py:627` | DAG 执行完成后自动持久化历史计划（`success` 由节点完成率判定），持续累积可复用模板 |
| `_execute_dag_waves` / `execute_dag_with_replan` | `application/use_cases/dag_exec.py` | 主链路 DAG 执行器（按 wave 并行 + 失败重规划），SUBFLOW 分支加在此处 |
| `run_dag_node` | `application/use_cases/agent_stream_service.py` | 单节点执行（当前不区分 execution_mode，需增加五种模式路由） |
| `security_gateway.verify_four_layer_gate` | `application/use_cases/run_executor.py` 调用 | 四层安全门禁（函数调用，非 LangGraph 子图） |

### 已具备、需接入主链路的构件

以下构件代码已存在，但**未接入主执行链路**（`run_executor.execute_run` → `_execute_dag_plan`），需在本方案中接入：

| 构件 | 位置 | 当前状态 | 接入方式 |
|------|------|---------|---------|
| `PlanCompiler` | `domain/dynamic/services/plan_compiler.py` | 仅自身定义，无调用方 | 在 `build_plan_from_query` 产出 `DagPlan` 后调用 `compile()` 做四校验三优化 |
| `DagExecutorV2` | `domain/dynamic/services/dag_exec_v2.py` | 仅在 `port_group_impl.py` 引用，主链路用 `_execute_dag_waves` | **本方案不替换主链路执行器**，保持 `_execute_dag_waves` + `run_dag_node`；`DagExecutorV2` 的执行模式路由逻辑可选择性复用到 `run_dag_node` 中 |
| `ExecutionMode` 五种模式路由 | `domain/entities/execution_mode.py` | `run_dag_node` 未按模式分支，所有节点走统一路径 | 阶段一先接入 `ISOLATED` 模式路由（与现有统一路径等价），其余四种模式（COLLABORATIVE/FEDERATED/HANDOFF/CONDITIONAL）在后续阶段按需接入，避免阶段一范围膨胀 |

---

## 六、实施路径（分阶段）

### 阶段一：骨架落地（提升点 1、2、6）

**目标**：主 Workflow 外壳与 Plan 内核的边界机制跑通，`PlanCompiler` 接入主链路。

**任务：**

1. `FlowNode` 增加 `scope` 字段 + `is_guardian` 字段，`FlowNodeType` 增加 PLAN/SECURITY_GATE/APPROVAL/EXECUTE/SLA/CLOSURE；
2. `DagNode` 增加 `scope` 字段，默认 `"kernel"`；
3. 提供 `MainWorkflowBuilder` 固化主外壳骨架（sla_monitor 为守护节点，不在主链路 edges 中）；
4. `run_executor.execute_run` 读取 MAIN_WORKFLOW 骨架，按 `FlowNodeType` 分派到对应处理函数（融合模式，不引入第二套执行引擎）；
5. 新增 `ScopeGuard`，在 `Replanner` 产出新 `DagPlan` 后做作用域校验（对比新旧 plan，outer 节点不可变，递归到 SubflowNode 子流程节点）+ 审计；
6. 新增重规划风险复审：对比新旧 DagPlan 节点风险等级，HIGH/CRITICAL 升级需上交人工；
7. 定义 `KernelStateRef`，内核状态命名空间隔离；外壳通过 `PlanNodeOutput.dag_plan` 值传递读取内核产出，不直接访问 `state.kernel.*`；
8. 规划节点输入输出契约化；
9. **`PlanCompiler` 接入主链路**（`strict_mode=True`）：在 `build_plan_from_query` 产出 `DagPlan` 后调用 `PlanCompiler.compile()` 做四校验三优化，校验失败触发重规划或上交人工；
10. **PlanMemory 全等级匹配**：在 `build_plan_from_query` 前增加 `PlanMemoryRetriever.retrieve(complexity=...)` 匹配历史成功 DagPlan（L1~L4 全等级），命中则替换 `agent_slug` 为当前任务指定值，未命中进入下一阶段；匹配条件复用 `plan_memory_min_success_rate`（默认 0.3）+ `success_rate >= 0.8`；
11. **L1/L2 固定 DAG 模板匹配**：增强 `build_plan_from_query`，按 `plan_type` / query 特征匹配预置固定 DAG 模板（如单步执行型、两步串行型、带验证型），未命中则回退原硬编码模板（L1 单节点、L2 两步串行）；
12. `run_dag_node` 接入 `ExecutionMode.ISOLATED` 模式路由（与现有统一路径等价），其余四种模式后续阶段接入。

**验收**：

- 主 Workflow 可启动，按 trigger → plan → security_gate → approval → execute → closure → end 流转；
- `run_executor` 按 MAIN_WORKFLOW 骨架的 `FlowNodeType` 分派执行，无第二套执行引擎；
- sla_monitor 为后台守护节点，在 trigger 时启动，超时发中断信号并跳转 closure，不作为顺序节点出现在主链路 edges 中；
- Plan 产出的 `DagPlan` 经 `PlanCompiler`（`strict_mode=True`）校验，校验失败时不进入执行；
- 重规划产出的新 `DagPlan` 尝试修改 outer 节点时，`ScopeGuard` 拒绝并记录审计；
- 重规划引入未审批的 HIGH/CRITICAL 节点时，风险复审拦截并上交人工；
- 内核状态与外壳状态隔离，内核无法读写 `state.outer.*`；外壳通过 `PlanNodeOutput.dag_plan` 值传递读取 DagPlan；
- L1~L4 规划统一优先走 PlanMemory 匹配，命中时复用历史 DagPlan（agent_slug 已替换），未命中时按等级分流；
- L1/L2 PlanMemory 未命中时，先走固定 DAG 模板匹配，未命中再回退原硬编码模板；
- L3+ PlanMemory 未命中时，走 LLM 规划；
- `run_dag_node` 支持 `ISOLATED` 模式路由，其余模式暂走默认路径。

### 阶段二：SOP 子流程 + PG 持久化（提升点 3、10、11-后端）

**目标**：Plan 可调用固定 SOP 子流程；固定 DAG 持久化到 PG，运行时动态加载。

**任务：**

1. 扩展 `FlowNodeType.SUBFLOW`，定义 `SubflowNode`；
2. 在 `_execute_dag_waves` 的单节点执行路径（`run_dag_node` 入口）增加 SUBFLOW 分支，递归执行子 `FlowDefinition`；
3. 嵌套深度上限（默认 3 层）+ 循环调用检测；
4. `models.py` 新增 `FlowDefinitionModel`（`flow_definitions` 表），编写 Alembic 迁移 `v24_flow_definitions_table`；
5. `flow_repository.py` 用 `PostgresFlowRepository` 替换 `InMemoryFlowRepository`，保持 `FlowRepositoryPort` 契约不变；
6. `flows.py` CRUD 端点切换到 PG，新增 `publish` / `versions` 端点，保存前调用 `FlowDefinition.validate()`；
7. 新增 `FlowLoader`（LRU 缓存 + 版本失效），主 Workflow 外壳与 SubflowNode 均通过它加载；
8. 内置订单、请假、调度等 SOP 模板 + 主 Workflow 外壳默认模板初始化入库。

**验收**：

- Plan 产出含 SUBFLOW 节点的 DagPlan，执行时能正确拉起对应 SOP 模板并写回结果；
- 嵌套深度超限或循环调用时抛出明确异常；
- 子流程事件带 `parent_run_id`，操作台可展开查看；
- `flow_definitions` 表可读写，进程重启后 FlowDefinition 不丢失；
- `FlowLoader.load(flow_id)` 从 PG 加载，保存/发布后 `invalidate` 生效，下次运行加载新版本。

### 阶段三：SLA 与审批解耦（提升点 4、5）

**目标**：SLA 一等节点 + 审批与门禁解耦。

**任务：**

1. 新增 `SlaConfig` + `SlaMonitor` 守护类（`is_guardian=True`），trigger 时 `start()`、closure 时 `stop()`，收敛超时逻辑；
2. 将 `HITLApprovalService.timeout_at` 超时判断收敛到 `SlaMonitor`；
3. 重构 `security_gate`，移除 interrupt，仅产出 `risk_level`；
4. 新增 `approval_node`，封装 HITL 闭环（LOW 自动通过 / MEDIUM 异步通知 / HIGH 阻塞 / CRITICAL 多级）；
5. 审批结果驱动主 Workflow 边路由。

**验收**：

- LOW 风险任务自动通过，直接执行；
- HIGH 风险任务走人工审批闭环，超时由 `SlaMonitor` 守护触发自动跳转 closure；
- SLA 超时（含 execute 执行期间）触发降级，SLA 指标可观测；
- security_gate 不再调用 interrupt。

### 阶段四：事件与合规闭环（提升点 7、8、9）

**目标**：事件分层 + 合规闭环 + 重规划震荡抑制。

**任务：**

1. `EventBusPort.publish` 增加 `namespace` 参数，事件命名空间隔离（wf/kernel/subflow）；
2. 操作台按 run_id 聚合两层事件，提供外壳视图 + 内核视图 + 子流程视图；
3. 新增 `closure_node`（审计 + 脱敏 + 释放 + 合规校验）；
4. 重规划震荡抑制：同阶段≥3 次自动上交人工审批；
5. 合规校验规则可配置。

**验收**：

- 操作台可同时呈现外壳节点状态与内核动态 DAG；
- closure 节点完成审计落库、敏感数据清理、资源释放、合规校验；
- 重规划震荡被抑制，同阶段≥3 次自动上交人工；
- 合规校验失败时标记 run 为 `non_compliant` 并告警。

### 阶段五：前端可视化设计器（提升点 11-前端）

**目标**：通过可视化拖拽编排固定 DAG（主 Workflow 外壳 + SOP 模板），保存发布到 PG。

**任务：**

1. 基于 `dag_canvas.py` 的 G6 渲染模式新增 Workflow Designer 组件；
2. 左侧节点面板：列出全部 `FlowNodeType`（含 PLAN/SECURITY_GATE/APPROVAL/EXECUTE/SLA/CLOSURE/SUBFLOW 等），拖拽到画布；
3. 画布交互：节点连线（生成 `FlowEdge`，支持 `condition` 条件配置）、删除、拖动；
4. 右侧属性面板：选中节点配置 `agent_slug`、`condition_expr`、`max_iterations`、`parallel_node_ids`、`metadata`、`scope`；
5. 实时校验：调用 `FlowDefinition.validate()` 校验拓扑，错误高亮提示；
6. 保存为 `draft` / 发布为 `published`，版本历史可切换，支持 JSON 导入导出；
7. 对接 `flows.py` 的 CRUD / publish / versions API。

**验收**：

- 可通过拖拽创建一个含 trigger→plan→execute→end 的 Flow，保存后 PG 中可查到；
- 发布后 `POST /flows/{flow_id}/run` 可执行，结果正确；
- 拓扑错误（无 START/END、有环、边端点不存在）实时高亮提示；
- 支持 JSON 导入导出 `FlowDefinition`。

---

## 七、评分与预期

### 7.1 当前评分（按 v2 指标，100 分制）

| # | 维度 | 权重 | 子指标得分(1-10) | 加权得分 |
|:-:|------|:----:|:----:|:----:|
| 1 | 复杂问题处理能力 | 24% | 拆解8 / 多约束7 / 模糊7 / 可执行性8 | 18.2 |
| 2 | 动态适应性与重规划 | 16% | 异常重规划8 / 热生效7 / 震荡6 / 自适应5 | 11.1 |
| 3 | Agent协同与冲突消解 | 12% | 检出7 / 消解7 / 分工7 / 共享7 | 8.4 |
| 4 | 安全性 | 12% | 拦截8 / 权限7 / 审计7 / 脱敏5 | 8.4 |
| 5 | 支持项目规模 | 10% | 规模7 / 衰减6 / 分布式7 / 隔离7 | 6.7 |
| 6 | Token消耗成本 | 8% | 单耗6 / 无效6 / 单位成本6 / 预算7 | 4.9 |
| 7 | 可扩展性 | 6% | 接入8 / 策略6 / 扩容7 / 租户7 | 4.4 |
| 8 | 生产就绪度 | 5% | 可观测8 / 自愈7 / 告警7 / 灰度6 | 3.5 |
| 9 | 架构简洁性 | 4% | 耦合5 / 清晰度7 / 测试6 | 2.3 |
| 10 | 官方技术栈利用 | 3% | 原生8 / 跟随7 / 协议7 | 2.2 |
| | **合计** | **100%** | | **70.1 / 100** |

### 7.2 落地后预期评分

| # | 维度 | 权重 | 预期加权得分 | 增益来源 |
|:-:|------|:----:|:----:|------|
| 1 | 复杂问题处理能力 | 24% | 21.5 | SUBFLOW 复用 SOP，拆解与可执行性提升 |
| 2 | 动态适应性与重规划 | 16% | 13.0 | 震荡抑制 + 边界安全的重规划 |
| 3 | Agent协同与冲突消解 | 12% | 9.0 | 子流程隔离减少冲突面 |
| 4 | 安全性 | 12% | 10.5 | 审批解耦 + 合规闭环 + 作用域强制 |
| 5 | 支持项目规模 | 10% | 7.8 | 子流程模块化 + PG 持久化多实例共享提升承载 |
| 6 | Token消耗成本 | 8% | 5.5 | SOP 复用减少重复规划 Token |
| 7 | 可扩展性 | 6% | 5.3 | SOP 模板化 + 可视化编排降低接入成本 |
| 8 | 生产就绪度 | 5% | 4.5 | SLA 节点 + 事件分层 + 运行时热更新 |
| 9 | 架构简洁性 | 4% | 3.3 | 外壳骨架清晰化 + 配置化减少硬编码 |
| 10 | 官方技术栈利用 | 3% | 2.4 | 复用 LangGraph interrupt 等原生特性 |
| | **合计** | **100%** | **85.8 / 100** | 提升约 16 分 |

### 7.3 评分依据

- **维度 1 增益（+3.3）**：SUBFLOW 使标准化 SOP 复用，规划可执行性与覆盖率提升，`PlanCompiler` 四校验三优化保证产出质量；
- **维度 2 增益（+1.9）**：震荡抑制降低重规划轮次，作用域强制（`ScopeGuard`）避免越界重规划，`DagPlan.version` 版本化保证并发安全；
- **维度 4 增益（+2.1）**：审批与门禁解耦、合规闭环节点、作用域强制三层安全，`AuditLogger` 哈希链防篡改；
- **维度 5 增益（+1.1）**：子流程模块化 + PG 持久化使流程可跨多实例共享，版本化管理提升大规模承载能力；
- **维度 7 增益（+0.9）**：SOP 模板化 + 可视化编排使新流程接入成本下降，`FlowLoader` 运行时动态加载无需重启；
- **维度 8 增益（+1.0）**：SLA 一等节点使超时可观测可降级，事件分层使操作台可同时呈现内外两层，PG 持久化 + 热更新提升可运维性。

---

## 八、风险与对策

| 风险 | 影响 | 对策 |
|------|------|------|
| 主 Workflow 骨架固化后灵活性下降 | 业务变化需改骨架 | 骨架仅含通用控制节点，业务逻辑在内核动态规划；骨架变更走版本化发布（`FlowDefinition.version`） |
| SUBFLOW 嵌套过深导致栈溢出 | 执行崩溃 | 嵌套深度上限（默认 3 层）+ 循环调用检测，超限抛 `SubflowDepthExceededError` |
| 作用域校验误伤合法 patch | 执行失败 | 校验规则明确（仅 outer 节点受保护），kernel 节点可自由修改；校验失败有明确异常信息 |
| 审批与门禁解耦后风险判定遗漏 | 高危任务漏审 | security_gate 产出的 risk_level 强制驱动 approval，未评级默认 CRITICAL |
| 事件分层后查询复杂度上升 | 操作台性能 | 按 run_id 建聚合索引，事件按命名空间分区；子流程事件带 parent_run_id 关联 |
| 内核状态隔离后跨层数据传递困难 | 信息丢失 | 通过明确的输入输出契约传递（PlanNodeInput / PlanNodeOutput），不直接共享状态 |
| SLA 超时收敛后审批超时行为变化 | 兼容性 | 保留 `HITLApprovalService.timeout_at` 字段作为兼容，超时判断统一由 sla_monitor 驱动 |
| 可视化配置引入错误流程 | 运行失败 | 保存前强制 `FlowDefinition.validate()` 校验拓扑，仅 `published` 版本可运行，draft 不可执行 |
| PG 缓存与数据库不一致 | 运行旧版本 | `FlowLoader` 采用 LRU + 显式失效（保存/发布后 `invalidate`），不依赖 TTL；运行中 Run 锁定启动版本 |
| 多实例下版本竞争 | 并发保存冲突 | `flow_definitions` 表 `(flow_id, version)` 唯一约束，同版本保存走 update 而非 insert |
| PlanMemory 匹配到过时或不相关计划 | 复用低质量计划导致执行失败 | 时间衰减（`plan_decay` half_life 默认 720h）+ `success_rate >= 0.8` 双重过滤；命中后统一经 `PlanCompiler` 校验，校验失败自动回退下一阶梯 |
| PlanMemory 冷启动时匹配总失败 | 退化为全量模板/LLM 规划 | 冷启动期 PlanMemory 为空，匹配失败自动回退固定模板（L1/L2）或 LLM（L3+），行为不退化 |
| 重规划引入未审批的高风险节点 | 执行内容风险升级绕过审批 | 重规划后增加风险复审：对比新旧 DagPlan 节点风险等级，HIGH/CRITICAL 升级暂停执行并上交人工审批；复审写入 `AuditLogger` |
| sla_monitor 守护任务未正常停止 | 资源泄漏 | closure 节点统一调用 `SlaMonitor.stop()`；run 异常终止时通过 `finally` 块兜底停止守护任务 |

---

## 九、验收标准

1. **边界强制**：重规划产出的新 `DagPlan` 尝试修改主 Workflow outer 节点时，`ScopeGuard` 拒绝并记录审计（`is_security_event=True`）；
2. **SOP 复用**：Plan 可产出 SUBFLOW 节点，执行时拉起对应 SOP 模板并正确回写结果；
3. **嵌套安全**：子流程嵌套深度≥3 层或循环调用时抛出明确异常；
4. **SLA 闭环**：`sla_monitor` 为后台守护节点，trigger 时启动、closure 时停止；任务超时（含 execute 执行期间）触发 `wf.{run_id}.sla.timeout` 事件并跳转 closure，SLA 指标可观测；
5. **审批解耦**：security_gate 仅产出 risk_level（不调用 interrupt），approval 节点独立完成 HITL 闭环；
6. **审批策略**：LOW 自动通过 / MEDIUM 异步通知 / HIGH 阻塞审批 / CRITICAL 多级审批；
7. **事件聚合**：操作台按 run_id 同时呈现外壳节点状态与内核动态 DAG，子流程可展开；
8. **合规闭环**：closure 节点完成审计落库（哈希链）、敏感数据清理、资源释放、合规校验；
9. **震荡抑制**：同阶段重规划≥3 次自动上交人工审批；
10. **三级阶梯规划**：L1~L4 统一先做 PlanMemory 匹配（命中复用并替换 agent_slug）；未命中时 L1/L2 走固定 DAG 模板匹配（未命中回退原硬编码模板），L3+ 走 LLM 规划；所有产出 DagPlan 经 `PlanCompiler`（`strict_mode=True`）校验；
11. **状态隔离**：内核只能读写 `state.kernel.*`，无法触及 `state.outer.*` 字段；外壳通过 `PlanNodeOutput.dag_plan` 值传递读取内核产出，不直接访问内核状态；
12. **PG 持久化**：`flow_definitions` 表可读写 FlowDefinition，进程重启后不丢失，支持版本化与 draft/published 状态；
13. **运行时动态加载**：`FlowLoader.load(flow_id)` 从 PG 加载，保存/发布后缓存失效，下次运行加载新版本（热更新，无需重启）；
14. **可视化编排**：前端 Workflow Designer 支持拖拽节点、连线、属性配置、实时校验、保存发布，保存后 PG 中可查到对应 FlowDefinition；
15. **重规划风险复审**：重规划引入原计划未审批的 HIGH/CRITICAL 节点时，风险复审拦截并上交人工审批，复审记录写入 `AuditLogger`；
16. **四层门禁与风险分级分工**：四层门禁在 trigger 节点执行（身份/权限/配额/风控，与 DagPlan 无关），security_gate 在 plan 之后执行（基于 DagPlan 内容风险分级），两者职责不重叠。