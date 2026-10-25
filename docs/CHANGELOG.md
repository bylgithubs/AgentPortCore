# AgentPortCore 变更日志

所有重要变更记录在此文件中，格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

---

## v0.3.1 — 2026-10-21

> **Observability 三支柱闭环 + metrics 全链路埋点 + ProductB Facade**
> Prometheus metrics 从 contracts 层统一注册，OTLP exporter 可选导出，Adapter /metrics 端点暴露

### 🏗️ 架构升级

- **contracts/observability/metrics.py**: Prometheus 9 指标统一注册 — `ensure_metrics()` 返回 Counter/Gauge/Histogram dict，Layer 2/3 均可安全 import
- **EngineOrchestrator 全链路 metrics 埋点**: runs_total (入口/AAIF/quota/正常返回) + run_duration histogram + quota_tokens_consumed_total
- **Adapter /metrics 端点**: `GET /metrics` → `prometheus_client.generate_latest()`，PlainTextResponse 格式
- **ProductB Knowledge QA Facade**: `apps/product_b/` Layer 2 Application Facade — `answer_from_knowledge_base()` + `multi_source_qa()`，workspace 注册

### 🛡️ Metrics 埋点矩阵

| 组件 | 指标 | 位置 |
|------|------|------|
| EngineOrchestrator | `ahex_runs_total` (subject, status) | run() 入口 + 三个 return 点 |
| EngineOrchestrator | `ahex_run_duration_seconds` (status) | run() 三个 return 点 |
| AAIFGovernance | `ahex_aaif_checks_total` (checkpoint, result, severity) | run() Step 0 |
| FederationRouter | `ahex_federation_router_duration_seconds` (level) | route_task() |
| QuotaPortImpl | `ahex_quota_concurrency_active` (subject) + `ahex_quota_calls_total` (subject) | check_multi_dimension() |
| InterventionPortImpl | `ahex_circuit_breaker_state_total` (level, state) + `ahex_circuit_breaker_failures_total` (level) | _cb_record_failure() + _cb_reset() |

### ⚡ OTel OTLP Metrics Exporter

- **startup/observability.py**: `_init_otlp_metrics()` — 当 `settings.otel_exporter == "otlp"` 时自动初始化 MeterProvider + OTLPMetricExporter + PeriodicExportingMetricReader (15s 周期)
- **环境变量驱动**: `OTEL_ENABLED` / `OTEL_EXPORTER_OTLP_ENDPOINT` / `OTEL_SERVICE_NAME` (docker-compose api/worker 已注入)

### 🔧 Helm Chart OTEL 配置

- **values.yaml**: `observability.otel.exporter` 默认 `otlp`，新增 `prometheusScrape` 配置块
- **_helpers.tpl**: OTLP exporter 时自动追加 OTEL_ENABLED/OTEL_EXPORTER_OTLP_ENDPOINT/OTEL_SERVICE_NAME env vars

### 🎯 可测试性增强

- **EngineOrchestrator clock 注入**: 新增 `clock: ClockPort | None` 参数，FakeClock 可用于 QuotaPort 时间 mock
- **CoreFacade clock 参数透传**: CoreFacade(clock=...) → _QuotaAdapter(clock=clock)

### 📦 依赖

- **prometheus-client==0.26.0**: 生产级轻量 metrics 库

---

## v0.2.0 — 2026-10-20

> **CAS Lease 分布式调度 + DAG Wave 编排 + 六边形架构固化**
> 三层六边形架构升级：adapter→application→domain(stable+dynamic) 硬边界铁律

### 🏗️ 架构升级

- **三层六边形固化**: contracts + adapter + application + domain(stable+dynamic) + apps
- **六边形领域内核**: domain(纯 Protocol) / infrastructure(适配器) 严格分离
- **Schema 物理隔离**: agentportcore(引擎) / product_a(产品) 独立 schema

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
- **新增 agentportcore CLI 入口**: `[project.scripts] agentportcore`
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
> contracts/ports.py = 唯一 9 Port Group Protocol 契约源

### 🏗️ 架构升级

- **Adapter Layer 落地**（v0.3.0 时标注为 Layer 1，按从外到内边界对齐约定重映射为 **Layer 3**）: `engine/adapters/` 目录 — FastAPI REST + CLI 两种外部入口
  - FastAPI: `/v1/run`, `/v1/permissions/check`, `/v1/quota/*`, `/v1/semantic/decompose`, `/v1/eval`, `/v1/data/*`
  - CLI: `run` / `quota` / `decompose` / `perms` 四 subcommand
  - **硬边界**: adapters 只 import `application.EngineOrchestrator` + `contracts.ports`
- **Application Facade 统一编排**: `EngineOrchestrator.run()` 全链路串联 Permission → Quota → Planning.build_graph → Planning.execute_plan → Intervention.evaluate(level="all") → DataModel.save
- **contracts/ports.py**: 覆盖 Stable Core 5 Port Group + Dynamic Core 4 Port Group 共 9 组 Protocol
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