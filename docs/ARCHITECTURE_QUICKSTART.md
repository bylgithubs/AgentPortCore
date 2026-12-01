# AgentPortCore 架构快速入门

## 一句话定位

**双核心端口-适配器架构（DCPAA）** — Core 内部 stable + dynamic 双核心硬隔离（稳定域 6 Port 组 + 动态域 4 Port 组），LangGraph 1.2 Wave 级并行驱动，10 条架构铁律守护边界。

> 全名：契约优先的双核心端口-适配器架构（CFDCPAA）。
> 端口-适配器架构（Ports and Adapters Architecture）由 Alistair Cockburn 于 2005 年提出。
> 本项目 Domain Core 按变化速率拆分为 stable + dynamic 双核心，是对经典端口-适配器架构的核心增强。

### Layer 编号约定（数字越小越基础，Layer 0 = 地基）

| Layer | 角色 | 物理目录 | 铁律违规范围 |
|-------|------|---------|-------------|
| **4（最外）** | 产品消费层（可选） | `apps/product_a/`、`frontend/` | 铁律不约束 |
| **3（外围）** | 适配器层（入站 + 出站方向） | `server/`、`agents/`、`interfaces/`、`infrastructure/`、`protocol/`、`orchestrator/`、`planning/` | Rule 1-3 |
| **2（中间）** | 应用门面层（统一编排） | `application/` | Rule 4-6 |
| **1（最内）** | 领域核心层（stable + dynamic 双核心） | `domain/stable/`、`domain/dynamic/`、`domain/ports/` | Rule 7-9 |
| **0（地基）** | 跨包契约层 | `contracts/`、`shared/` | Rule 10（Core 不能反向依赖） |

---

## 架构速记（DCPAA Layer 0-4）

```
┌────────────────────────────────────────────┐
│ Layer 3: 适配器层 (外围，入站+出站方向)      │  ← Rule 1-3：禁止 import domain.*.services
│  server/ agents/ interfaces/ infrastructure │
└────────────────────────┬───────────────────┘
                         │ CoreFacadePort / DynamicPortBundle (构造注入)
┌────────────────────────▼───────────────────┐
│ Layer 2: 应用门面层 (中间，编排用例)        │  ← Rule 4-6：禁止直连 stable/services 等
│  application/use_cases/  services/          │
└────────────────────────┬───────────────────┘
                         │ CoreFacadePort / DynamicPortBundle (构造注入)
┌────────────────────────▼───────────────────┐
│ Layer 1: 领域核心层 (最内，双核心域)         │  ← Rule 7-9：内部硬隔离
│ ┌─ stable/ ─────┐ ┌─ dynamic/ ─────────┐  │
│ │ 6 Port 组     │ │ 4 Port 组 + Bundle │  │
│ │ + CoreFacade  │ │ + LangGraph StateGraph│  │
│ └───────────────┘ └────────────────────┘  │
└────────────────────────┬───────────────────┘
                         │ Domain 定义 Port Protocol
┌────────────────────────▼───────────────────┐
│ Layer 0: 跨包契约层 (地基，contracts/ + shared/) │
└────────────────────────────────────────────┘

  （可选最外层）Layer 4：apps/product_a/ → HTTP → Layer 3 Engine API
```

## 快速上手

### 1. 我要在 Application 层调用稳定域能力

```python
# ✅ 正确：通过 CoreFacadePort 访问
from agentportcore.engine.domain.stable import get_core_facade

async def my_use_case():
    facade = get_core_facade()
    allowed = facade.permission.check("user-1", "execute", "agent")
    risk = facade.tool_risk.assess_tool("bash", {"cmd": "rm -rf"})
    quota_ok = await facade.quota.check("chatbot", cost=10)

# ❌ 错误：直接 import Service 实现
from agentportcore.engine.domain.stable.services.governance import GovernanceEngine
```

### 2. 我要调用动态域能力（规划/协作）

```python
# ✅ 正确：通过 DynamicPortBundle 访问
from agentportcore.engine.domain.dynamic import get_dynamic_bundle

async def plan_and_execute(user_query: str, run_id: str, run_handler):
    # 规划与执行统一走双态编排主路径（application 层），不再走 bundle.planning
    from agentportcore.engine.application.use_cases.dag_plan import build_plan_tiered
    from agentportcore.engine.application.use_cases.dag_exec import execute_dag_with_replan

    tiered = await build_plan_tiered(
        user_query=user_query, complexity_level="L3",
        plan_type="full_orchestration", primary_agent="researcher_agent",
    )
    results = await execute_dag_with_replan(
        run_id=run_id, plan=tiered["plan"], run_handler=run_handler,
    )
    # 计划生命周期细粒度管理（节点 CRUD / 状态 / 重算 waves）仍走 DynamicPortBundle
    bundle = get_dynamic_bundle()
    bundle.planning.recompute_waves(plan_id="...")
    return results

# ❌ 错误：直接 import DagPlanBuilder / FederationRouter 等 Service
# ❌ 错误：bundle.planning.build_graph / execute_plan（已废弃，主路径已收口到双态编排）
```

### 3. 我要在 Core 内部实现一个新 Service

```python
# 放在 domain/stable/services/ 或 domain/dynamic/services/
# 内部可以自由 import 同层 Service，但不能跨稳定/动态边界
from agentportcore.engine.domain.stable.services.governance import GovernanceEngine  # ✅
from agentportcore.engine.domain.dynamic.services.plan_builder import DagPlanBuilder   # ❌ stable 不能 import dynamic
```

### 4. 架构铁律检查

```bash
# 本地 pre-commit hook 已集成，每次提交自动运行
uv run python -m agentportcore.engine.architecture_boundary_checker .
# → BOUNDARY CHECK: PASSED (0 violations)
# → BOUNDARY CHECK: FAILED (N violations)  违规项会列出文件:行号 -> import 语句
```

## Port 组速查表

### 稳定域 6 Port 组 → CoreFacadePort 聚合

| Port | 职责 | 常用方法 |
|------|------|---------|
| PermissionPort | RBAC 权限 | `check(subject, action, resource)` + `set_role(subject, role)` |
| QuotaPort | 多维度配额治理 | `check` / `consume` / `check_multi_dimension` / `get_status` |
| ConsistencyPort | CAS Lease 分布式锁 | `acquire_lease` / `release_lease` |
| DataModelPort | 统一 CRUD 接口 | `get` / `save` / `delete` / `list` / `query` |
| EngineServicePort | 多引擎路由 | `route(engine_type, **kwargs)` |
| ToolRiskPort | LLM 工具调用风险评估 | `assess_tool(tool_name, tool_args)` |

### 动态域 4 Port 组 → DynamicPortBundlePort 聚合

| Port | 职责 | 底层实现 |
|------|------|---------|
| PlanningPort | 计划生命周期细粒度管理（节点 CRUD / 状态 / replan / 重算 waves） | PlanEntity 存储 + Replanner + checkpoint |
| DynamicCollaborationPort | 联邦路由 + 加权共识 | FederationRouter + BoundedCollaborationOrchestrator |
| SemanticPort | Intent 分类 + 复杂度评估 | ComplexityEstimator + SemanticRouter |
| InterventionPort | L1/L2/L3 三层评估 + 人工评审 | eval_engine + HumanReviewQueue |

## 十铁律开发 Checklist

写代码前问自己这 10 个问题（对应 Rule 1–10）：

- [ ] **Rule 1** 我在 `server/` / `agents/` / `adapters/` / `protocol/` / `infrastructure/` / `orchestrator/` / `planning/` 下？→ 不能 import domain.*.services
- [ ] **Rule 2** 我从 domain.dynamic 顶层 import 了 DagPlanBuilder 等 Service？→ 违规！用 bundle.planning
- [ ] **Rule 3** 我从 domain.stable 顶层 import 了 GovernanceEngine 等？→ 违规！用 facade.tool_risk
- [ ] **Rule 4** 我在 `application/` 下？→ 只能 import Port 协议 + CoreFacade/DynamicPortBundle
- [ ] **Rule 5** 我在 application 下从 domain.dynamic 顶层 import Service？→ 违规
- [ ] **Rule 6** 我在 application 下从 domain.stable 顶层 import Service？→ 违规
- [ ] **Rule 7** 我在 stable/ 下？→ 不能 import dynamic/
- [ ] **Rule 8** 我在 dynamic/ 下？→ 不能 import stable/services/（用 CoreFacadePort）
- [ ] **Rule 9** 我在 domain/ 下 import 了 domain.services 老路径？→ 分流到 stable.services 或 dynamic.services
- [ ] **Rule 10** 我在 domain/ 下 import 了 contracts.llm/storage/auth/knowledge？→ 违规！Core 不能依赖基础设施层（唯 contracts.observability 豁免）
- [ ] 附加：我在 TYPE_CHECKING 块里放了 services import？→ 仍违规！只允许 Port 协议

## UnifiedOrchestrator 统一编排（2026-11-04 落地）

**LangGraph StateGraph 原生实现的完整编排层**，替代之前的自研 DagExecutor：

| 路由 | 条件 | 路径 |
|------|------|------|
| L1 direct_run | 单任务 | complexity_eval → direct_run → end |
| L2 simple_plan | 2 任务内 | complexity_eval → planner_simple → execute_waves → evaluate |
| L3 full_plan | 多任务/需并行 | complexity_eval → planner → execute_waves（多 wave 并行）→ evaluate → reflect |
| L4 deep_dispatch | 需深度检索 | complexity_eval → deep_dispatch → **子 UnifiedOrchestrator 递归嵌套** |

**OTel 全链路**：所有节点通过 `_tracer_span` contextmanager 包裹，自动 span 生命周期管理

**LangGraph v1.2 核心 API**：`Command(goto=list[Send])` + `Annotated[dict, reducer]` 解决并行状态写入

## Workflow-Led 主骨架 + DagPlan 内核

外层确定性 `FlowDefinition` 骨架，内层动态 DagPlan（`build_plan_tiered` 四级阶梯生成），在 `execute` 节点按 source 分流委托 `execute_dag_with_replan` 或 `SwarmV20Agent` 运行：

```
trigger → plan → security_gate → approval ──approved──→ execute → closure → end
                                            └─rejected/timeout─→ closure
```

- 骨架节点：trigger / plan / security_gate / approval / execute / sla_monitor(守护) / closure
- 领域模型：`FlowDefinition` / `FlowNode` / `FlowEdge` / `FlowNodeType`（`domain/entities/flow.py`）
- 骨架构建：`MainWorkflowBuilder`（`domain/dynamic/services/main_workflow.py`）
- 节点处理器：security_gate/approval/closure 在 `workflow_nodes.py`（主路径与自定义 Flow 共用）；主路径 trigger/plan/execute 调度外壳在 `application/use_cases/main_skeleton_runner.py`（plan 调用 `build_plan_tiered`，execute 委托 `dag_exec.py::execute_dag_with_replan`）；自定义 Flow 端点由 `application/use_cases/flow_run.py` 驱动
- 运行时动态重分类：`DynamicExecutionModeClassifier`（`domain/dynamic/services/dynamic_execution_mode.py`）

## 认知记忆六层架构

`CognitiveMemoryOrchestrator`（`agents/memory/orchestrator.py`）统一协调：

| 层 | 职责 | 入口 |
|----|------|------|
| core | 身份/偏好/目标 | `semantic_store.py`（`core_priority` 字段） |
| semantic | 事实知识（向量检索） | `semantic_store.py` |
| episodic | 事件历史 | `episodic_store.py` |
| procedural | 技能/操作模式 | `procedural_store.py` |
| session | 会话上下文 | `session_memory.py` |
| working | 单次推理黑板（token 裁剪） | `working_memory.py` |

生命周期：`pre_run_boost(query)` → 运行 → `post_run_consolidation(run_id, output)`

角色策略：`AGENT_MEMORY_POLICY`（planner/executor/coder/analyst/default 差异化配置）

## 输入输出结构化契约

| 模型 | 位置 | 用途 |
|------|------|------|
| `RunInputPayload` | `domain/entities/run_input.py` | 统一输入（message / agent_context / content_blocks / multimodal_summary） |
| `ContentBlock` | `domain/entities/content_block.py` | 多模态内容块（type/storage_url/mime/text/metadata） |
| `TaskSpec` / `TaskPlan` | `planning/models.py` | 强类型 DAG 规划（Pydantic BaseModel，内置去重/依赖/循环校验） |

`Run.parsed_input` 将 `input_payload` dict 解析为 `RunInputPayload`。

## 技术栈速查

| 层 | 选型 |
|---|---|
| 语言 | Python 3.13+ / TypeScript 5.x |
| 后端编排 | LangGraph 1.2.16 StateGraph（**UnifiedOrchestrator**：L1-L4 路由 + OTel）+ LangChain 1.3 |
| 前端 | Vue 3.x + Vite + pnpm workspace |
| 数据库 | ParadeDB pg18 + asyncpg |
| 质量 | pytest 9 / basedpyright / ruff / architecture_boundary_checker |

## 相关文档

- `corenotes/scheme2-three-layer-hexagon-dynamic-core-domain.md` — 完整实施方案
- `docs/ADR-001-port-protocol-source.md` — Port 契约源决策记录
- `README.md` — 项目总览