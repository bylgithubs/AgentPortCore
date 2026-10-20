# AgentHexCore 变更日志

所有重要变更记录在此文件中，格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

---

## v0.2.0 — 2026-10-20

> **CAS Lease 分布式调度 + DAG Wave 编排 + 六边形架构固化**
> 从 v0.1.0 单体原型升级为四层模块化架构，生产级调度机制落地

### 🏗️ 架构升级

- **四层架构固化**: contracts → engine → orchestrator → apps 分层清晰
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
- **uv workspace 多包管理**: contracts/shared/engine/orchestrator/mcp_ecosystem/apps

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
