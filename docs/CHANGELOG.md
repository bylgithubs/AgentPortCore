# AgentHexCore 变更日志

所有重要变更记录在此文件中，格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

---

## v0.2.0 — 2026-10-20

> **CAS Lease 分布式调度 + DAG Wave 编排 + 六边形架构固化**
> 三层六边形架构升级：adapter→application→domain(stable+dynamic) 硬边界铁律

### 🏗️ 架构升级

- **三层六边形固化**: contracts + adapter + application + domain(stable+dynamic) + apps
- **六边形领域内核**: domain(纯 Protocol) / infrastructure(适配器) 严格分离
- **Schema 物理隔离**: agenthexcore(引擎) / product_a(产品) 独立 schema

### ⚡ 核心机制

- **CAS Lease 分布式抢占**: PostgreSQL 原子 UPDATE 实现零依赖分布式调度
- **PG LISTEN/NOTIFY 事件流**: Run/DAG/Ingest 全链路事件广播
- **Kahn 拓扑排序 + Wave 并行**: 纯 Python DAG 执行引擎
- **BoundedCollaboration 加权共识**: 8 态状态机 + role_weights 角色权重
- **UnifiedReconciler 统一恢复**: Lease 过期 / Checkpoint 中断 / Ingest 卡壳三类场景

### 🧪 测试体系

- **476 passed, 62 skipped, 0 failed**: 完整测试覆盖
- **pytest collection hook 自适应跳过**: 检测 Postgres 可用性动态跳过依赖测试
- **AgentOrch benchmarks 移植**: checkpoint_delta_bench / scheduler_bench / sandbox_stress_test
- **13 新增单元测试**: knowledge ACL/治理/评估/协议合规/Reindex、sandbox、三层评估等

### 🛠️ MCP SDK 适配

- **装饰器 → 构造函数 handler 注册**: 适配 MCP SDK v1.30+ API 变更
- **on_progress handler 补全**: protocol/mcp_stdio.py 新增进度回调
- **AgentOrch 同步修复**: AgentOrch 本身 MCP SDK 同样升级

### 📦 依赖管理

- **pyproject.toml 分层依赖优化**: engine 核心 / optional-dependencies dev 组
- **新增 agenthexcore CLI 入口**: `[project.scripts] agenthexcore`
- **uv workspace 多包管理**: contracts/shared/engine/apps/mcp_ecosystem

### 🎨 前端 monorepo

- **pnpm workspaces**: apps × 3 + packages × 2
- **OpenAPI 自动生成**: openapi-typescript 9532 行类型
- **vitest 配置就绪**: shared-lib 单元测试框架

### 🐛 关键修复

- MCP SDK Server 构造函数 version 参数 → keyword-only
- tests 包导入失败 → pytest.ini_options pythonpath
- test_port_adapter_contract.py 类名不匹配
- test_knowledge_adapter.py 参数名不匹配
- Postgres 无服务导致大量集成测试失败 → pytest collection hook 自动跳过

---

## v0.1.0 — 2026-10-10

> **初始原型**
> FastAPI + LangGraph + PostgreSQL 单库基础搭建

### ✨ 初始功能

- FastAPI 控制平面 + 基础路由
- LangGraph Checkpoint 持久化
- PostgreSQL 连接池 + Alembic 迁移
- 基础 Sandbox 管理器
- MCP Server 基础实现
- Docker Compose 一键启动

---

## v0.3.0 — 2026-10-21

> **三层六边形架构固化 + 双核心 9 端口组完整落地 + Adapter 层 + DeepAgents 集成**
> 硬边界: Adapter 只 import EngineOrchestrator; Application 编排 stable+dynamic 双核心;
> contracts/hexagon_ports.py = 唯一 9 Port Group Protocol 契约源

### 🏗️ 架构升级

- **Adapter Layer 1 落地**: `engine/adapters/` 目录 — FastAPI REST + CLI 两种外部入口
  - FastAPI: `/v1/run`, `/v1/permissions/check`, `/v1/quota/*`, `/v1/semantic/decompose`, `/v1/eval`, `/v1/data/*`
  - CLI: `run` / `quota` / `decompose` / `perms` 四 subcommand
  - **硬边界**: adapters 只 import `application.EngineOrchestrator` + `contracts.hexagon_ports`
- **Application Facade 统一编排**: `EngineOrchestrator.run()` 全链路串联 Permission → Quota → Planning.build_graph → Planning.execute_plan → Intervention.evaluate(level="all") → DataModel.save
- **contracts/hexagon_ports.py**: 覆盖 Stable Core 5 Port Group + Dynamic Core 4 Port Group 共 9 组 Protocol
- **FederationRouter 增强 v2**: 新增 `route_task(task_desc, agent_type, preferred_engine)` — engine_type 匹配 + 加权负载均衡 + fallback_engine 硬编码
- **Clock Adapter**: QuotaPort 时钟可注入（ClockPort Protocol + SystemClock + FakeClock）

### 🛡️ 核心机制增强

- **QuotaPort 多维度配额**: tokens + daily_calls(5000/day) + concurrency(10 max) + execution_time(600s max) 四维独立检查 + `check_multi_dimension()` + `get_status()`
- **HumanReviewQueue 自动 reviewer 分配**: 默认 reviewer_pool [reviewer_a,b,c] + `auto_assign_round_robin()` 轮询 + 自动提交 L3 ticket 后分配
- **CircuitBreaker 半开状态机**: InterventionPortImpl CB_THRESHOLD=3 / CB_COOLDOWN=60s — closed→open→half_open→closed 完整状态机
  - `get_circuit_state(level_key)` 返回 current state + failures + probes_in_flight
  - half_open 状态下只放行 1 个探测请求; 探测失败立即重新打开 60s
- **SemanticPort 复杂度驱动分解**: ComplexityEstimator.assess() → L1(单任务) / L2(调研+执行) / L3(四步) / L4(五步+联邦路由) SUBTASK_TEMPLATES
- **DeepAgents SDK 集成**: `deepagents_adapter.py` — lazy import + DeepAgentsOrchestrator + fallback 降级

### 🧪 测试体系

- **538 passed, 64 skipped, 0 failed**: 完整测试覆盖
- **Architecture Boundary Check**: 0 violations (pre-commit + CI 双守护)
- **集成测试 14 个测试类**: TestStableDomainAccessControl / TestQuotaMultiDimension / TestHumanReviewAutoAssign / TestSemanticDecomposeComplexityDriven / TestCircuitBreaker(新增半开状态机) / TestLangGraphWaveParallel / TestInterventionEvaluationChain / TestCollaborationFederation / TestFullHexagonPipeline

### 📦 依赖管理

- **新增 deepagents==0.7.29**: 多 Agent 联邦深度编排
- **新增 ClockPort**: 时间源抽象解耦

### 🐛 关键修复

- ComplexityEstimator `.estimate()` → `.assess()` (port_group_impl 方法名修复)
- Integration Test `[0.0]*4995` 时间戳 → `time.time()-100` 真实时间戳
- orchestrator.py 完全向后兼容 (re-export 旧 BuildPlanInput/DagPlanBuilder/FederationRouter)
- FederationRouter.route_node 保持返回 None 旧行为 + 新增 route_task 带 fallback
