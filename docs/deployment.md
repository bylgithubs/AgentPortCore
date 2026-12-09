# AgentPortCore 生产级分布式部署 Runbook

> 后端优先 · K8s Operator 模式 · CAS 租约抢占 · Helm Chart · 多租户 RLS 隔离

## 一、架构总览

```
┌─────────────────────────────────────────────────────────┐
│                    Kubernetes Cluster                   │
│                                                         │
│  ┌───────────────┐   ┌─────────────────────────────┐   │
│  │   ingress-     │──▶│        API Gateway (FastAPI)│   │
│  │   nginx / ALB │   │   replicas: 2-10 (HPA)      │   │
│  └───────────────┘   └──────────┬──────────────────┘   │
│                                 │                       │
│                    x-tenant-id header                   │
│                                 ▼                       │
│  ┌─────────────────────────────────────────────────┐   │
│  │         K8s Controller (watch AGENTPORTCORE CRDs)    │   │
│  │  AgentRun ─▶ POST /runs ─▶ CAS lease dispatch   │   │
│  │  AgentFlow─▶ POST /flows ─▶ poll nodesStatus     │   │
│  │  AgentTenant─▶ ConfigMap + Secret auto-create    │   │
│  └─────────────────────────────────────────────────┘   │
│                                                         │
│  ┌─────────────────────────────────────────────────┐   │
│  │   Worker Nodes × N (HPA 2-20 replicas)          │   │
│  │   CAS acquire_lease → run executor → heartbeat   │   │
│  └──────────────────────┬──────────────────────────┘   │
│                         │                               │
│  ┌──────────────────────▼──────────────────────────┐   │
│  │        ParadeDB pg18 (primary + replica)          │   │
│  │   ── RLS row-level security on 20+ tables       │   │
│  │   ── 20 Alembic migrations (41 表全覆盖)         │   │
│  └─────────────────────────────────────────────────┘   │
│                                                         │
│  Observability: Prometheus → Grafana (+ Tempo + OTel)  │
└─────────────────────────────────────────────────────────┘
```

## 二、前置依赖

| 依赖 | 版本 | 安装命令 |
|------|------|----------|
| kubectl | ≥ 1.28 | `brew install kubectl` |
| helm | ≥ 3.14 | `brew install helm` |
| kind / minikube | kind ≥ 0.24 | `brew install kind` |
| docker | ≥ 25 | Docker Desktop |
| metrics-server | latest | `helm upgrade --install metrics-server bitnami/metrics-server` |
| cert-manager | ≥ 1.14 | `kubectl apply -f https://github.com/cert-manager/cert-manager/releases/download/v1.14.0/cert-manager.yaml` |

## 三、一键部署 (本地 kind)

```bash
# 1. 创建 kind 集群
make helm-install CLUSTER=kind

# 2. 等待 Pod Ready
kubectl wait --for=condition=Ready pod -l app.kubernetes.io/component=api -n agentportcore --timeout=120s
kubectl wait --for=condition=Ready pod -l app.kubernetes.io/component=worker -n agentportcore --timeout=120s

# 3. 验证
make helm-template           # dry-render Helm templates
make helm-lint               # Helm Chart lint
kubectl port-forward svc/agentportcore-api 5050:5050 -n agentportcore
curl http://localhost:5050/health
```

## 四、API / Worker 分离部署

### 4.1 API Gateway (对外暴露)

```bash
helm upgrade --install agentportcore-api deploy/helm/agentportcore \
  --namespace agentportcore --create-namespace \
  --set worker.replicaCount=0 \
  --set controller.enabled=false \
  --set autoscaling.api.enabled=true \
  --set autoscaling.api.minReplicas=3 \
  --set autoscaling.api.maxReplicas=20 \
  --set ingress.enabled=true \
  --set ingress.host=api.yourdomain.com
```

### 4.2 Worker Pool (内部)

```bash
helm upgrade --install agentportcore-worker deploy/helm/agentportcore \
  --namespace agentportcore --create-namespace \
  --set api.replicaCount=0 \
  --set controller.enabled=false \
  --set autoscaling.worker.enabled=true \
  --set autoscaling.worker.minReplicas=5 \
  --set autoscaling.worker.maxReplicas=50 \
  --set autoscaling.worker.targetCPUUtilizationPercentage=75 \
  --set nodeSelector.role=worker
```

### 4.3 Controller (单实例，watch CRDs)

```bash
helm upgrade --install agentportcore-controller deploy/helm/agentportcore \
  --namespace agentportcore --create-namespace \
  --set api.replicaCount=0 \
  --set worker.replicaCount=0 \
  --set controller.enabled=true \
  --set controller.replicaCount=1
```

## 五、CRD 使用示例

### AgentRun (触发一次 Agent 运行)

```yaml
apiVersion: agentportcore.io/v1alpha1
kind: AgentRun
metadata:
  name: hello-world-001
  namespace: agentportcore
spec:
  agent: openai-chat
  tenant: demo-tenant
  inputs:
    message: "你好，请介绍一下自己"
    stream: true
---
# Controller 自动 reconcile:
#   ADDED  → POST /runs → CAS lease dispatch → Worker 执行
#   status.phase: Pending → Running → Completed
# DELETED → POST /runs/{id}/cancel
```

### AgentFlow (DAG 编排)

```yaml
apiVersion: agentportcore.io/v1alpha1
kind: AgentFlow
metadata:
  name: research-pipeline
  namespace: agentportcore
spec:
  tenant: demo-tenant
  nodes:
    - id: research
      agent: web-search
    - id: analyze
      agent: data-analyst
      dependsOn: [research]
    - id: report
      agent: markdown-writer
      dependsOn: [analyze]
      verify: true
---
# Controller reconcile:
#   POST /flows → GET /flows/{id} polling → status.nodesStatus 同步
```

### AgentTenant (多租户)

```yaml
apiVersion: agentportcore.io/v1alpha1
kind: AgentTenant
metadata:
  name: acme-corp
  namespace: agentportcore
spec:
  plan: enterprise
  rate_limit_rpm: 600
  max_runs_concurrent: 50
  api_key: sk-prod-xxx...
---
# Controller 自动创建:
#   ConfigMap: tenant=acme-corp (配额配置)
#   Secret:    tenant-acme-corp-api-key (hash存储)
# DB: RLS ENABLE → USING (tenant_id = current_setting('app.tenant_id'))
```

## 六、Helm Values.yaml 全参数注释表

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `replicaCount` (api) | 2 | API Gateway 初始副本 |
| `replicaCount` (worker) | 2 | Worker 初始副本 |
| `replicaCount` (controller) | 1 | Controller 副本 (生产建议 1) |
| `autoscaling.api.enabled` | true | API HPA 开关 |
| `autoscaling.api.minReplicas` | 2 | API HPA 最小副本 |
| `autoscaling.api.maxReplicas` | 10 | API HPA 最大副本 |
| `autoscaling.worker.enabled` | true | Worker HPA 开关 |
| `autoscaling.worker.minReplicas` | 2 | Worker HPA 最小副本 |
| `autoscaling.worker.maxReplicas` | 20 | Worker HPA 最大副本 |
| `database.url` | postgresql://... | Postgres 连接串 |
| `database.poolSize` | 20 | DB 连接池大小 |
| `podSecurityContext.runAsNonRoot` | true | 生产级安全加固 |
| `podSecurityContext.runAsUser` | 1000 | 非 root 用户 |
| `securityContext.seccompProfile.type` | RuntimeDefault | seccomp 沙箱 |
| `securityContext.capabilities.drop` | [ALL] | 权限最小化 |

## 七、CAS 租约抢占 · Worker 故障转移

```
Worker-1 acquire_lease("run-001", lease_timeout=30s) → ✅ owner
Worker-2 acquire_lease("run-001")                    → ❌ CAS fail
[Worker-1 crashes, lease expires at t=30s]
Worker-2 acquire_lease("run-001")                    → ✅ stale lease reclaimed
```

**关键保证**：Postgres `UPDATE ... WHERE owner IS NULL OR lease_expires_at < NOW()` 在多 worker 并发下**恰好一个成功**。集成测试验证了 3  workers 竞态 → 1 成功 2 失败。

## 八、Observability 一键启动

```bash
# 本地 Prometheus + Grafana + Tempo + OTel Collector 全套
make obs-up     # 启动
make obs-logs   # 查看日志
make obs-down   # 关闭

# Grafana Dashboard: http://localhost:3000 → "AgentPortCore - Full Stack Observability"
#   ├── 🏗️ 概览: Run 速率 / 活跃 Workers / Duration P50-P99
#   ├── 🎯 终态分布: Agent 路由 / CAS Lease 冲突
#   └── 🔐 安全 & Token: Security Violations / Token 消耗趋势
```

**Langfuse 自身指标归一**：Langfuse 无原生 Prometheus 端点，其 web/worker 进程的运行指标（`http_server/client_request_duration_seconds` 等）经 `OTEL_EXPORTER_OTLP_ENDPOINT` 以 OTLP 流入 `otel-collector`，由 collector 的 prometheus exporter 在 `:8889` 暴露，Prometheus 通过 `otel-collector` scrape job 统一抓取（指标带 `exported_job="langfuse-web"` / `"langfuse-worker"` 标签）。已设置 `OTEL_TRACES_EXPORTER=none` / `OTEL_LOGS_EXPORTER=none`，仅导出 metrics，避免与业务 trace/log 双写。

**统一 trace 跳转**：三系统（Tempo / Langfuse / 自研审计）的 trace_id 统一使用 `run_id_to_trace_id_hex(run_id)`（SHA-256 前 32 位）的确定性映射，根 span 创建、A2A `traceparent` 注入、Langfuse trace/score 写入共用此函数（OTel 标准与 Langfuse SDK v5 均要求 32-hex trace_id）；原始 `run_id` 仅写入 span attribute / metadata 便于 UI 检索，保证三系统可互相关联。`GET /v1/trace-view/{trace_id}` 一次性返回 Grafana Tempo（用 hex 映射查询）、Langfuse、自研审计面板的 deep link，响应含 `otel_trace_id` 字段，前端在 Runs 列表「外链」下拉中调用，无需跨系统手动拼接。

**已知项 · 采样策略（放量前评估）**：当前 OTel 业务 span 与 Langfuse LLM 观测均为全采，未配置独立采样率/尾采样。全采保证了开发期链路完整与评测样本不丢失，但生产放量前需结合 QPS、存储成本（Tempo 对象存储 / Langfuse ClickHouse）评估：OTel 侧通过 `otel-collector` 的 `probabilistic_sampler` / `tail_sampling` processor 配置采样，Langfuse 侧通过其采样配置控制写入；此项为放量前专项决策，当前默认全采。

## 九、DB Migration 管理

### 9.1 基本命令

```bash
make migration-new MSG="add new table"  # 创建新 revision (autogenerate)
make migration-head                     # 查看当前版本
make migration-up                       # 升级到 head
make migration-down                     # 回滚 1 个
make migration-downgrade-all            # 清空 (开发用)
make migration-check                    # CI 校验: 所有 migration 有真实 DDL
```

### 9.2 完整 Revision ↔ 语义对照表 (20 步)

| Revision | 说明 | 文件名 |
|----------|------|--------|
| `bbbad13ed06e` | 初始 schema (users, projects, conversations, tenants, sessions 等核心表) | `bbbad13ed06e_initial_schema.py` |
| `a1b2c3d4e5f6` | tenants 表 + tenant_id 回填 | `a1b2c3d4e5f6_add_tenants_table.py` |
| `c7d8e9f0a1b2` | pgvector 扩展 (ParadeDB pg18 原生支持，标准 Postgres 需 CREATE EXTENSION vector) | `c7d8e9f0a1b2_add_vector_extension.py` |
| `d8e9f0a1b2c3` | 扩展 knowledge schema (knowledge_files, knowledge_chunks) | `d8e9f0a1b2c3_expand_knowledge_schema.py` |
| `e9a1b2c3d4f5` | knowledge 平台 ACL / folder / versioning | `e9a1b2c3d4f5_knowledge_platform_acl_folder_versioning.py` |
| `f1a2b3c4d5e6` | ingest tasks + pg_search (formerly pg_bm25) | `f1a2b3c4d5e6_add_ingest_tasks_and_pg_bm25.py` |
| `g2h3i4j5k6l7` | stat triggers | `g2h3i4j5k6l7_add_stat_triggers.py` |
| `h4i5j6k7l8m9` | RLS (Row Level Security) 启用，tenant-scoped 表 | `h4i5j6k7l8m9_enable_row_level_security.py` |
| `j0k1l2m3n4o5` | reindex tasks + rls key unified (no-op) | `j0k1l2m3n4o5_reindex_tasks_and_rls_key_unified.py` |
| `k1l2m3n4o5p6` | plans + plan_steps 表 | `k1l2m3n4o5p6_add_plans_and_plan_steps.py` |
| `l1m2n3o4p5q6` | fix tenants schema (branch point) | `l1m2n3o4p5q6_fix_tenants_schema.py` |
| `m2n3o4p5q6r7` | message_content_blocks_multimodal (branch A) | `m2n3o4p5q6r7_add_message_content_blocks_multimodal.py` |
| `m1n2o3p4q5r6` | run_events 表 (branch B) | `m1n2o3p4q5r6_add_run_events_table.py` |
| `n4o5p6q7r8s9` | knowledge 多模态字段 (branch A 继续) | `n4o5p6q7r8s9_add_multimodal_fields_to_knowledge.py` |
| `merge_heads_001` | merge two heads (m1n2o3p4q5r6 + n4o5p6q7r8s9) → 单一主线 | `merge_heads_001_merge.py` |
| `q1r2s3t4u5v6` | agent_memory_entries + agent_procedural_entries | `q1r2s3t4u5v6_add_agent_memory_tables.py` |
| `r1s2t3u4v5w6` | knowledge_bases.embedding_backends (multi-vector hybrid retrieval) | `r1s2t3u4v5w6_add_embedding_backends.py` |
| `s1t2u3v4w5x6` | agent_config_instances 表 | `s1t2u3v4w5x6_add_agent_config_instances.py` |
| `t1u2v3w4x5y6` | **HEAD** — 补齐 28 张缺失业务表 (a2a_tasks, agent_checkpoints, agent_runs 等) | `t1u2v3w4x5y6_add_missing_model_tables.py` |

### 9.3 完整链路图 (20 步)

```
<base> → bbbad13ed06e → a1b2c3d4e5f6 → c7d8e9f0a1b2 → d8e9f0a1b2c3 →
e9a1b2c3d4f5 → f1a2b3c4d5e6 → g2h3i4j5k6l7 → h4i5j6k7l8m9 →
j0k1l2m3n4o5 → k1l2m3n4o5p6 → l1m2n3o4p5q6 ─┬─→ m2n3o4p5q6r7 → n4o5p6q7r8s9 ─┐
                                              │                                │
                                              └─→ m1n2o3p4q5r6 ────────────────┤
                                                                               ↓
                                                              merge_heads_001 → q1r2s3t4u5v6 →
                                                              r1s2t3u4v5w6 → s1t2u3v4w5x6 →
                                                              t1u2v3w4x5y6 ← HEAD (42 表全覆盖)
```

### 9.4 回滚策略 (Downgrade)

**生产回滚流程 (PIN 版本降级)：**

```bash
# Step 1: 确认当前版本
python -m alembic heads                    # → t1u2v3w4x5y6

# Step 2: 回滚到指定 revision (PIN 版本)
# 例: 回滚到合并点 (drop 最后 5 步)
python -m alembic downgrade merge_heads_001

# Step 3: 验证回滚结果
python scripts/check_migrations.py --verify --dsn "$(cat ~/.pg/dsn.txt)"
python scripts/prod-init-db.py --dsn-file ~/.pg/dsn.txt --verify

# Step 4: 如需恢复到 HEAD
python -m alembic upgrade head
```

**增量回滚 (开发/测试环境)：**

```bash
# 回滚 1 步
python -m alembic downgrade -1

# 回滚全部 (→ base，开发用)
python -m alembic downgrade base
```

**蓝绿回滚 (生产推荐)：**

1. 绿环境 upgrade head + smoke test → 成功
2. 切流量到绿
3. 蓝环境 downgrade 到目标 PIN 版本 + 保留
4. 如绿环境出问题，切回蓝 (downgrade 过的版本仍然在线)

### 9.5 Schema 关键设计

```
search_path = "$user", public
  └─ $user 展开为连接用户名 (如 agentportcore)
  └─ init-postgres.sql CREATE SCHEMA agentportcore
  └─ Alembic/SQLAlchemy create_all 自动建到 agentportcore schema

init-postgres.sql 幂等（仅做 alembic 不负责的初始化，业务表由 alembic 建）:
  - CREATE SCHEMA IF NOT EXISTS agentportcore
  - CREATE EXTENSION IF NOT EXISTS vector / pg_search / pg_trgm / pg_cron
  - pg_jieba / zhparser 自动探测: pg_available_extensions 查后跳过
    (ParadeDB pg18 不带中文分词扩展)
  - 创建 langfuse 独立 database（与主业务库物理隔离）
  - 注册 pg_cron 定时任务（alembic 主迁移不负责 cron，此处为唯一注册点）

pg_cron 部署约定（ParadeDB 镜像）:
  - compose postgres 服务追加 command: postgres -c cron.database_name=$POSTGRES_DB
  - 挂载 scripts/paradedb-bootstrap.sh 覆盖镜像内置 10_bootstrap_paradedb.sh，
    移除其在 postgres 库预建 pg_cron 的逻辑，避免与 cron.database_name 冲突报错
  - pg_cron 扩展由 init-postgres.sql 在业务库创建，cron.job 表随之落在业务库

env.py 零导入原则:
  - env.py 只 import logging, sqlalchemy, alembic — 零业务依赖
  - 所有 DDL 在 migration 脚本里显式定义
  - ensure_initialized() → subprocess 独立进程跑 Alembic, 不污染主进程 NullPool

schema 自感知 (全部 3 个脚本):
  - prod-init-db.py: _detect_target_schema() 从 search_path 解析
  - check_migrations.py: DROP+CREATE DB 后重建 agentportcore schema + extension
  - import_from_agentorch.py: 源和目标各 detect schema, SQL 全加前缀

### 9.6 生产安全加固

```
prod-init-db.py --execute CONFIRM 二次确认:
  默认 dry-run, 显式 --execute 后强制输入 "CONFIRM" 才真 DROP
  --yes/-y 绕过 (CI 自动化用, 无交互)

check_migrations.py LIVE fcntl 并发锁:
  - fcntl.LOCK_EX | LOCK_NB 同一时刻只允许一个 LIVE check 进程
  - 防多个 check_migrations --live 同时 DROP+CREATE DB 互相踩
  - .check_migrations.lock 文件锁在项目根目录

/health/db-version 端点:
  - HealthResponse.schema.db_version: str | None
  - HealthResponse.schema.db_heads_match: bool | None  ← db_version 是否等于 alembic heads
  - 实时探测 agentportcore.alembic_version 表 version_num
  - Prometheus metric: db_migration_heads_match{revision="xxx"} = 1.0/0.0
  - Prometheus metric: db_migration_current_revision{revision="xxx"} = 1.0

  PromQL 告警规则:
  ```yaml
  groups:
    - name: agentportcore-db
      rules:
        - alert: DBSchemaDrift
          expr: db_migration_heads_match == 0
          for: 2m
          labels: {severity: critical}
          annotations:
            summary: "DB schema drift detected"
            description: "alembic_version mismatch with heads — schema drift possible"
        - alert: DBMigrationNotApplied
          expr: db_migration_current_revision{revision=~".+"} == 0
          for: 10m
          labels: {severity: warning}
  ```

  Grafana Dashboard 查询:
  ```promql
  # 当前 deployment revision
  db_migration_current_revision
  
  # 是否与 heads 一致
  db_migration_heads_match
  
  # /health HTTP probe
  probe_success{job="agentportcore-health"}
  ```

script.py.mako AgentPortCore 改进模板:
  - _SCHEMA = "agentportcore" 常量
  - psycopg.sql.Identifier 安全拼接提示
  - upgrade/downgrade 严格对称注释
  - 零业务导入原则: env.py 不 import AgentPortCore 代码
```


## 十、CI/CD Pipeline

```yaml
jobs:
  1. migration-check  → 检查 Alembic migrations 全有真实 DDL
  2. lint             → ruff check + format
  3. openapi-check    → OpenAPI spec 不允许静默变更
  4. type-check       → basedpyright + vue-tsc
  5. test-unit        → pytest unit tests
  6. test-integration → pytest integration (含 CAS failover 8 个)
  7. helm-validate    → helm lint + template
  8. docker-build     → 多阶段 uv sync 构建
```

## 十一、Makefile 常用命令 (60 个)

| 分类 | 命令 | 用途 |
|------|------|------|
| 开发 | `make dev-up` / `dev-down` | docker compose 本地开发 |
| 测试 | `make test` / `make test-integration` | pytest |
| Helm | `make helm-install` / `helm-uninstall` / `helm-lint` | K8s 部署 |
| 构建 | `make docker-build` / `docker-push` | 多阶段镜像 |
| Migration | `make migration-up` / `migration-down` | Alembic |
| Observability | `make obs-up` / `obs-down` | Prometheus + Grafana |
| OpenAPI | `make openapi-gen` / `openapi-check` | FastAPI spec |
| Chaos | `make chaos-test` | CAS lease failover 模拟 |
| Pre-commit | `make pre-commit-install` / `pre-commit-run` | hooks |

## 十二、多租户 RLS 架构

```python
# middleware/__init__.py — 已实现
class TenantContextMiddleware(BaseHTTPMiddleware):
    # 1. 从 X-API-Key 或 X-Tenant-ID header 解析 tenant
    # 2. 设置 ContextVar[Tenant]
    # 3. 所有 Repository 方法自动使用 tenant_id 过滤

# SQL — RLS policy (h4i5j6k7l8m9 migration)
ALTER TABLE agent_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON agent_runs
    USING (tenant_id = current_setting('app.tenant_id', true));
```
## 十三、pgvector 向量持久化 (PlanMemory)

PlanMemory 采用 **pgvector 优先 + 内存自动降级** 双后端架构，无需 pgvector 即可运行，启用后提供生产级向量检索。

### 启用步骤

```bash
# 1. 安装 pgvector 扩展 (PostgreSQL 实例内)
CREATE EXTENSION IF NOT EXISTS vector;

# 2. 配置环境变量
export APP_PLAN_MEMORY_ENABLED=true
export DATABASE_URL=postgresql://user:pass@host:5432/agentportcore

# 3. 运行 alembic migration
cd engine && alembic upgrade head
# 自动创建 plan_memory_entries 表 + ivfflat 向量索引
```

### ivfflat 索引配置

```sql
CREATE INDEX plan_memory_entries_query_vec_idx
ON plan_memory_entries
USING ivfflat (query_vector vector_cosine_ops)
WITH (lists = 100);

CREATE INDEX plan_memory_entries_plan_vec_idx
ON plan_memory_entries
USING ivfflat (plan_vector vector_cosine_ops)
WITH (lists = 100);
```

- `lists = sqrt(rows)` 是经验值，首次建索引建议 100-200
- 数据量 > 10 万条时重建索引 `REINDEX INDEX plan_memory_entries_query_vec_idx`

### 降级行为

- 连接 pgvector 失败 → 自动切换到内存模式，日志 `[PlanMemory] pgvector unavailable, falling back to memory backend`
- 内存模式功能相同，仅进程重启后数据丢失