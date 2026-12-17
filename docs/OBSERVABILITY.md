# 可观测性与追踪体系

> 本文档是 AgentPortCore **可观测性与追踪体系** 的权威设计文档，覆盖全链路追踪（OpenTelemetry）、指标体系（自研 + Prometheus 双轨）、SLO 合规追踪、告警与根因分析、A2A 跨节点 trace 上下文传播，以及与 Langfuse 数据平面的集成。评测体系（质量度量与门禁）见 [EVALUATION.md](./EVALUATION.md)，两者为生产者—消费者关系：本体系产出 trace / metrics，评测的 `auditability` / `latency` / `token_cost` 三维度在线消费这些数据。项目架构见 [ARCHITECTURE.md](./ARCHITECTURE.md) / [PORT_ADAPTER.md](./PORT_ADAPTER.md)。

---

## 📚 AgentPortCore 文档索引

| 文档 | 读者 | 内容 |
|------|------|------|
| [README.md](../README.md) | 所有人 | 项目总览、特性地图、快速启动 |
| [ARCHITECTURE.md](./ARCHITECTURE.md) | 所有开发者 | 项目架构全景 |
| [PORT_ADAPTER.md](./PORT_ADAPTER.md) | 架构师 / 资深后端 | 契约优先的双核心端口-适配器 |
| [ORCHESTRATION.md](./ORCHESTRATION.md) | 后端 / 架构师 | 双态编排：外层主骨架 + 四级阶梯规划 |
| [PERMISSION.md](./PERMISSION.md) | 后端 / 安全 | RBAC + ReBAC + ABAC 组合权限 + 独立授权服务 |
| [MEMORY.md](./MEMORY.md) | 后端 | 六层认知记忆架构与协调器 |
| [KNOWLEDGE.md](./KNOWLEDGE.md) | 后端 | RAG / 知识库（ParadeDB 多策略检索管道） |
| **[OBSERVABILITY.md](./OBSERVABILITY.md)** | **后端 / SRE** | **可观测性与追踪体系（本文档）** |
| [EVALUATION.md](./EVALUATION.md) | 后端 / QA | 三层评测集体系 + 17 维官方框架能力评分 |
| [ARCHITECTURE_QUICKSTART.md](./ARCHITECTURE_QUICKSTART.md) | 新入职者 | 5 分钟快速理解架构 |
| [deployment.md](./deployment.md) | SRE / 运维 | 生产部署 Runbook、K8s Helm |

---

## 1. 定位与目标

AgentPortCore 的可观测性体系以 **「全链路可定位 + 指标可度量 + 异常可告警 + 默认零外部依赖不影响主流程」** 为第一目标，是运行时质量的基础设施。核心设计原则：

1. **三支柱一体**：Traces（OpenTelemetry 全链路 Span）+ Metrics（自研采集器 + Prometheus 双轨）+ 告警（SLO 违约 + 错误率 / 延迟门控），统一由 `observability` 模块承载。
2. **确定性关联**：业务侧 `run_id` 即 `trace_id`，通过 `run_id_to_trace_id_hex` 确定性映射到 OTel 32-hex trace_id，使同一请求可在 Tempo / Langfuse / 审计控制台三个系统中无关联查询地定位到同一上下文（`/trace-view/{trace_id}` 一键生成三系统 deep link）。
3. **跨节点传播**：A2A（Agent-to-Agent）协作按 W3C Trace Context 标准注入 / 提取 `traceparent`，实现跨 Agent 节点的端到端 trace 串联。
4. **best-effort 降级**：OTel exporter、Langfuse、LLM gateway 任一外部依赖不可达时，静默降级为内存 / 控制台模式，绝不阻断 run 主路径；保证默认零外部依赖下系统全绿可复现。
5. **内存有界**：所有进程内缓存（trace / run 指标 / histogram 样本 / SLO 违约历史 / 评测结果）均设容量上限并按插入顺序淘汰最旧，避免长期运行内存无界累积。
6. **与评测解耦但互通**：本体系是 trace / metrics 的**生产者**；评测体系通过 `eval_trace_collector` 消费这些数据产出 `auditability` / `latency` / `token_cost` 在线分，两者经 Langfuse 共享数据平面互通，但不反向依赖（详见 §13）。

---

## 2. 总体架构

### 2.1 分层视图

```
┌──────────────────────────────────────────────────────────────────────────────┐
│  API 层   engine/server/routers/observability.py（471 行）                    │
│   /trace-view/{id} · /metrics · /metrics/prometheus · /otel/traces            │
│   /otel/step-spans · /slo · /slo/breaches · /hitl/*  等                       │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │ 调用
┌───────────────────────────────────▼──────────────────────────────────────────┐
│  基础设施层   engine/infrastructure/observability/（10 模块，2484 行）               │
│   otel_tracer.py（700） ★ 全链路追踪 + Langfuse LLM span 镜像（setup_langfuse）      │
│   metrics.py（220）        自研指标采集器（counters/gauges/histograms/run）     │
│   metrics_prometheus.py（287）  Prometheus 文本导出                             │
│   metrics_alert.py（73）   错误率 / 延迟 / SLO 违约告警门控                            │
│   slo_tracker.py（245）  ★ SLO 合规追踪 + 连续违约自动回滚                      │
│   alert_service.py（428）  AlertCategory / AlertSeverity / fire_and_forget    │
│   eval_trace_collector.py（205） ★ 取数桥梁：tracer/metrics → 评测 adapter 维度      │
│   step_tracer.py（153）/ step_span_bridge.py（126）  step 级 span 桥接           │
│   logger_adapter.py（47）  日志适配                                             │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │ 依赖
┌───────────────────────────────────▼──────────────────────────────────────────┐
│  契约层   contracts/observability/（保留包路径，不再承载应用指标）                  │
│   prometheus_client 默认 Registry 仅导出官方 python_* 运行时指标                  │
├──────────────────────────────────────────────────────────────────────────────┤
│  启动层   engine/server/startup/observability.py                              │
│   初始化 OTel exporter（none/console/otlp）· Langfuse · Prometheus metrics     │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │ 导出
┌───────────────────────────────────▼──────────────────────────────────────────┐
│  部署层   deploy/observability/ + docker-compose.yml                          │
│   otel-collector → tempo（trace 后端）+ langfuse v4 OTel 端点（trace 镜像）     │
│   prometheus → grafana（指标看板）· langfuse（+ clickhouse）：数据平面          │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 2.2 横切关注点

- **内存上限保护**（§9）：trace 2000 / run 指标 2000 / histogram 1000 / SLO 违约 2000，全链路对齐。
- **降级策略**（§10）：外部依赖 best-effort 静默降级。

---

## 3. 全链路追踪（OpenTelemetry）

核心实现：`engine/infrastructure/observability/otel_tracer.py`（709 行），对外暴露 `tracer` 单例与 `traced` 装饰器。

### 3.1 run_id ↔ trace_id 确定性映射

全项目唯一映射来源：`run_id_to_trace_id_hex(run_id)`（定义于 `shared/observability/trace_id.py`，`otel_tracer.py` 与 `evaluation/langfuse_client.py` 均从此导入复用）。

- 三系统统一：**Tempo / Langfuse / 审计控制台** 的 trace_id 一律取 `run_id_to_trace_id_hex(run_id)`（SHA-256 前 32 位，32-hex）。OTel 标准与 Langfuse SDK v5 均要求 trace_id 为 32-hex，原始 `run_id` 仅作为业务标识写入 span attribute / `metadata.run_id` 便于 UI 检索。
- 根 span 创建、A2A `traceparent` 注入、Langfuse trace/score 写入共用此映射函数，保证跨节点 trace 不断链、三系统可互相关联。
- 因此同一 `run_id` 可在 **Tempo / Langfuse / 审计控制台** 三个系统中定位到同一请求上下文，无需额外关联查询。
- A2A 跨节点传播的 `traceparent` 头中的 trace_id 同样取自该映射（见 §3.4），保证跨节点 trace 不断链。

### 3.2 Phase28 六层 Span 契约

`Phase28SixLayerSpanBuilder`（`otel_tracer.py:631`）将每个 run 拆解为六层语义 span，构成可审计的完备性契约：

| 层级（phase） | 语义 |
|--------------|------|
| `run` | run 根 span（端到端入口，`RunTraceContext` 统一创建） |
| `supervisor` | 外层主骨架监督 |
| `wave` | Kahn Wave 并行波次 |
| `node` | 骨架节点执行 |
| `replanner` | 动态重规划 |
| `reflection` | 反思 / 后处理 |

- `auditability` 评测维度即校验六层完备性：run 根 span 必现，必填 / 可选属性仅作用于 `phase` 属于六层契约的 span。
- trace 中混入的其他追踪 span（如 `security_gate` / `embeddings` / `llm_gateway`，无 `phase` 属性）**不属于**六层完备性契约，不计入缺失，避免对正常 run 误报。
- run 层不参与 optional 检查（run 根 span 来源两条路径、属性集不一致）。

### 3.3 三系统 Deep Link

`GET /trace-view/{trace_id}`（`routers/observability.py:124`）一键生成三大追踪体系的跳转链接，消除跨系统手动跳转的心智负担：

| 系统 | 链接生成规则 |
|------|------------|
| **Grafana Tempo** | `{grafana_base_url}/explore?left=<tempo traceId query>`，trace_id 用 `run_id_to_trace_id_hex` 映射值 |
| **Langfuse** | 配置 `langfuse_project_id` 时直达 `/project/{id}/traces/{trace_id}`，否则回退 trace 列表查询 |
| **审计控制台** | `{admin_console_base_url}/admin/runs?trace_id={run_id}` |

返回体同时包含 `otel_trace_id`（32-hex）、`exists_in_tracer`（进程内是否有该 trace 的 span），便于前端判定数据新鲜度。

### 3.4 A2A 跨节点 Trace Context 传播

按 W3C Trace Context 标准实现跨 Agent 节点的 trace 串联（`otel_tracer.py:598` 起）：

- **注入**：向 A2A 请求头写入 `traceparent: 00-{trace_id}-{span_id}-01`，其中 `trace_id` 取自 `run_id_to_trace_id_hex(run_id)`。
- **提取**：从入站请求头解析 `traceparent`，恢复上游 trace 上下文，使下游 Agent 的 span 挂接到同一 trace。
- 开关：`A2A_TRACE_CONTEXT_ENABLED`（`settings.py`，默认 `true`）。

### 3.5 Langfuse LLM Span 镜像

`otel_tracer.py` 的 `setup_langfuse` / `enter_langfuse_run_trace` 将 run 内的 LLM 调用 span 镜像到 Langfuse（与追踪的 OTel 路径并存），用于 LLM 可观测性看板。该镜像为 **best-effort**：Langfuse 不可达时静默降级，不影响 run。

> Langfuse 同时是评测体系的 score 数据平面（`emit_dimension_score` 唯一落库），追踪侧的 span 镜像与评测侧的 score 镜像共享同一 Langfuse 实例，详见 §7 与 §13。

### 3.6 内存上限：trace 缓存

`OTelTracer.MAX_IN_MEMORY_TRACES = 2000`（`otel_tracer.py:40`）：进程内保留的 trace 上限，超出后按插入顺序淘汰最旧记录，避免长期运行 `_spans` 只增不减导致内存泄漏。

---

## 4. 指标体系（Metrics）

采用 **自研采集器 + Prometheus 双轨**：自研 `MetricsCollector` 提供进程内 JSON 快照（`/metrics`），契约层 `prometheus_client` 全局 Registry 提供标准 Prometheus 文本导出（`/metrics/prometheus`），两者互补。

### 4.1 自研 MetricsCollector

`engine/infrastructure/observability/metrics.py`（220 行），单例 `metrics`：

- **Counters / Gauges / Histograms**：通用指标原语，`labels` 拼接为复合 key；`observe` 产出 count / sum / avg / p50 / p95 / p99 摘要。
- **TokenCounter**：`prompt_tokens` / `completion_tokens` / `total_tokens` / `estimated_cost_usd` / `calls_count`，由 `record_token_usage(run_id=...)` 回填 run 级真实 LLM usage。
- **LatencyTracker**：滑动窗口（`window_size=100`）p50 / p95 / p99，高频 `observe` 下截断保留最新样本。
- **run 级指标**：`start_run` / `end_run` / `record_step` 维护每个 run 的 start_time / status / duration_ms / steps / tokens；`end_run` 触发延迟与错误率告警门控（见 §5.3）。

### 4.2 Prometheus 导出（统一来源）

应用指标**统一**由 `MetricsCollector`（§4.1）采集并以 `agentportcore_*` 前缀导出，不再存在第二套指标来源。`engine/infrastructure/observability/metrics_prometheus.py` 的 `render_all()` 一次性拼接三段 Prometheus 文本：

1. `MetricsCollector` 快照（`agentportcore_*`：counters / gauges / histograms + run 级 + token/latency 摘要，`labels` 在渲染时展开为 Prometheus 标签维度）；
2. SLO 合规快照（`get_slo_tracker().prometheus_snapshot()`，见 §5）；
3. 官方运行时指标：`prometheus_client` 默认 Registry 仅导出 `python_*`（GC / 线程 / 内存等），**不再承载任何应用指标**。

FastAPI 端点 `/v1/metrics/prometheus` 调用 `render_all()`，由 Prometheus 抓取（见部署层 §2 架构图）。熔断器与联邦路由的写入点已迁入 `MetricsCollector`（`circuit_breaker_state` / `circuit_breaker_failures` / `federation_router_duration_seconds`），历史 `ahex_*` 前缀与 `contracts/observability/metrics.py` 已删除，避免新旧两套并存。

### 4.3 内存上限：指标缓存

- `MetricsCollector.MAX_IN_MEMORY_RUN_METRICS = 2000`：run 级指标上限，对齐 `OTelTracer` 的 trace 上限，超限按插入顺序淘汰最旧。
- `MAX_IN_MEMORY_HISTOGRAM_SAMPLES = 1000`：每个 histogram 保留最近样本数，高频 `observe`（HTTP / run / 心跳 / checkpoint）下截断保留最新 N 个。
- 已结束 run 的指标在评测取数完成前不立即删除，由容量上限统一回收。

---

## 5. SLO 追踪与告警

### 5.1 SLO 定义（9 项）

`engine/infrastructure/observability/slo_tracker.py`（245 行）中 `SLO_DEFINITIONS` 为单一事实来源：

| SLO | 目标 | 单位 | lower_is_better |
|-----|------|------|-----------------|
| `l1_success_rate` | 0.99 | % | false |
| `l2_success_rate` | 0.95 | % | false |
| `l3_success_rate` | 0.90 | % | false |
| `l1_p95_latency` | 10.0 | s | true |
| `l2_p95_latency` | 60.0 | s | true |
| `l3_p95_latency` | 180.0 | s | true |
| `replan_convergence_rate` | 0.85 | % | false |
| `oscillation_rate` | 0.03 | % | true |
| `config_hot_apply_latency` | 3.0 | s | true |

> 注：`latency` 在线评测（单 run 端到端时延相对 SLO 阈值的达成比）按 run 的 `complexity_level` 取 `l1_p95_latency`(10s) / `l2_p95_latency`(60s)；L3 暂无独立 p95 SLO，复用 L2 的 60s 阈值。群体 p95 / 吞吐 / 容量极限由离线 locust 压测覆盖（见 [EVALUATION.md §6](./EVALUATION.md)）。

### 5.2 SloTracker

- **滑动窗口**：`DEFAULT_WINDOW_SECONDS = 300`（5 分钟），按窗口采集各 SLO 样本并计算合规率。
- **连续违约自动回滚**：`DEFAULT_CONSECUTIVE_BREACHES_FOR_ROLLBACK = 3`，同一 SLO 连续 3 次不达标触发配置自动回滚（对接 config canary，见 API `/slo/evaluate`、`/config/canary/.../rollback`）。
- **违约历史上限**：`DEFAULT_BREACH_HISTORY_LIMIT = 2000`，防止违约历史无界增长。

### 5.3 告警门控

`metrics_alert.py`（73 行）提供三类阈值门控检查，在 `MetricsCollector.end_run` 中自动触发：

- `check_latency_alert`：单 run 时延超阈值（默认 p95 60s）。
- `check_error_rate_alert`：错误率超阈值（默认 10%）。
- `check_slo_breach_alert`：SLO 合规率跌破目标。

`alert_service.py`（428 行）定义 `AlertCategory` / `AlertSeverity`，`fire_and_forget_alert` 异步发射告警（不阻塞主路径）。

### 5.4 根因分析

`root_cause_analyzer.py` 基于 trace span 树与告警事件做根因定位，辅助 SLO 违约后的快速排查。

---

## 6. 可观测性 API 端点

`engine/server/routers/observability.py`（471 行），路由前缀见主路由注册。追踪 / 指标 / SLO 相关端点：

| 方法 | 端点 | 用途 |
|------|------|------|
| GET | `/trace-view/{trace_id}` | 生成 Tempo / Langfuse / 审计控制台三系统 deep link |
| GET | `/otel/traces` | trace 列表查询 |
| GET | `/otel/traces/{trace_id}` | 单 trace 的 span 详情 |
| GET | `/otel/step-spans` | step 级 span 查询 |
| GET | `/metrics` | 自研指标 JSON 快照（counters / gauges / histograms / system） |
| GET | `/metrics/prometheus` | Prometheus 文本格式导出（`text/plain; version=0.0.4`） |
| GET | `/slo` | SLO 合规状态总览 |
| GET | `/slo/breaches` | SLO 违约历史 |
| POST | `/slo/evaluate` | 触发一次 SLO 评估 |
| GET | `/hitl/approvals` | 人工审批队列（HITL，与评测闭环共享） |
| POST | `/hitl/approvals/{id}/approve` \| `/reject` | 人工审批通过 / 驳回 |

> 该 router 还承载 memory / blackboard / config canary / system / tool-health 等运维端点，不属于本追踪体系文档范围。

---

## 7. Langfuse 数据平面（追踪 + 评测共享）

Langfuse v4 self-hosted 是追踪与评测共享的**数据平面**，承载两类写入：

| 写入侧 | 内容 | 落库入口 | 性质 |
|--------|------|---------|------|
| 追踪侧 | 全链路 trace（含 LLM span）镜像 | 应用 OTel → `otel-collector` → Langfuse v4 OTel 端点 `/api/public/otel/v1/traces`（Basic Auth），写入 `events_full` | best-effort，LLM 可观测看板 |
| 评测侧 | 17 维能力维度 score | `evaluation/langfuse_client.emit_dimension_score`（唯一落库点） | 单一事实来源 |

- Langfuse v4 采用 `events_only` 写入模式：trace 必须走 OTel 端点（旧 `/api/public/ingestion` 被拒），UI 读取 `events_full` 表中 `is_root_observation = 1` 的根 span；collector 加 `x-langfuse-ingestion-version: 4` 头使 trace 直写新表、无 dual-write 延迟。
- 追踪侧的 span 镜像用于 LLM 调用链看板与耗时分析；评测侧的 score 镜像用于能力评分聚合、漂移检测、回归基线。
- 二者通过同一 `run_id`（= trace_id）关联，可在 Langfuse trace 视图中同时看到 span 与 score。
- S3 事件上传 bucket（`langfuse`）由 `docker-compose.yml` 的 `minio-init` 服务预创建（幂等），缺失会导致 web/worker 写入抛 `NoSuchBucket`、事件链路中断。
- Langfuse 不可达时，两侧均 best-effort 静默降级：追踪侧丢失 span 镜像但内存 trace 仍在；评测侧 L1 默认全绿不受影响（详见 [EVALUATION.md §7](./EVALUATION.md)）。

---

## 8. 部署拓扑

### 8.1 docker-compose 服务

| 服务 | 镜像 | 职责 |
|------|------|------|
| `otel-collector` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/opentelemetry-collector-contrib:0.168.0-nightly.d6ea30a`（原始 `otel/opentelemetry-collector-contrib`） | 接收 OTLP trace/metrics；trace 双写 Tempo + Langfuse v4 OTel 端点（Basic Auth），metrics 转发 Prometheus |
| `tempo` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/tempo:main-fe73c1d-2558-1`（原始 `grafana/tempo`） | trace 后端存储与查询 |
| `prometheus` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/prometheus:v3.16.0`（原始 `prom/prometheus:v2.54`） | 指标抓取 + 告警规则评估 |
| `grafana` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/grafana:13.2-slim`（原始 `grafana/grafana:11.6`） | trace / 指标看板，Tempo 数据源 |
| `langfuse` (+ `langfuse-clickhouse`) | Langfuse v4 self-hosted | trace / score / annotation 数据平面 |

> 镜像遵循项目「同类组件统一镜像」约定，Prometheus / Grafana 使用阿里云镜像仓库的 pinned 版本；Tempo / otel-collector / Langfuse 为官方源。缺少镜像时需手动处理（见 workspace 规则）。

### 8.2 配置文件清单（`deploy/observability/`）

| 文件 | 用途 |
|------|------|
| `otel-collector-config.yaml` | collector 管道配置（receivers / processors / exporters） |
| `tempo.yaml` | Tempo 存储配置 |
| `prometheus.yml` | Prometheus 抓取目标 |
| `alerting-rules.yml` | Prometheus 告警规则 |
| `grafana-datasource.yml` | Grafana 数据源 provisioning（Prometheus + Tempo） |
| `grafana/dashboards.yml` | Grafana 看板 provisioning |
| `grafana/agentportcore-runs.json` | run 维度看板 |

Engine 容器通过环境变量接入：`AGENTPORTCORE_OTEL_EXPORTER=otlp`、`OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4317`、`OTEL_SERVICE_NAME=agentportcore-api`（worker 同理）。

> **本地 PyCharm 调试**：API 跑在宿主机（不在 Docker 网络）时，`agentportcore-api:5050` 服务名无法解析，且 `otel_exporter` 默认为 `none`（trace 仅内存保留、不导出），会导致 Grafana / Tempo / Prometheus 三路均无数据。需在 `.env` 显式设置 `AGENTPORTCORE_OTEL_EXPORTER=otlp` + `OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317`；`prometheus.yml` 中的 `agentportcore-api-pycharm` / `agentportcore-worker-pycharm` job 通过 `host.docker.internal` 抓取宿主机端口（生产环境这两个 job 会 down，不影响容器内同名服务的正常 job）。

### 8.3 Langfuse 全栏目数据初始化（一键部署自动完成）

Langfuse v4 UI 各栏目数据来源不同，部分需主动初始化，否则重部署后栏目恒空。`make compose-up` 在服务就绪后自动执行 `scripts/bootstrap-langfuse.sh`（幂等 / best-effort，任一步失败仅告警不阻断部署），依次：

| 步骤 | 脚本 | 填充的 UI 栏目 | 说明 |
|------|------|---------------|------|
| 1 | `scripts/init-langfuse.py` | —（基础设施） | 幂等创建 org / project / API key，写回 `.env`；key 变化时自动重启 `agentportcore-api` / `worker` / `otel-collector` 加载新 key |
| 2 | `eval/scripts/ensure_langfuse_clickhouse_views.py` | Scores | 幂等创建 `default.traces` 视图，修复 v4 `events_only` 模式下 Scores 栏目 500 |
| 3 | `eval/scripts/sync.py push` | Prompts / Evaluators | Git → Langfuse 单向同步 judge/agent prompt + code evaluator（内容 hash 不变则跳过） |
| 4 | `eval/scripts/sync_skills_to_langfuse.py` | Skills | 同步 7 个 Agent 能力包 |
| 5 | `eval/scripts/sync_datasets_to_langfuse.py` | Datasets | 上传 l1/l2/l3 共 3099 条评测样本 |
| 6 | `eval/scripts/ensure_annotation_queues.py` | Human annotation | 幂等建标注队列并绑定 11 个 LLM judge 维度分 |
| 7 | `eval/scripts/bootstrap_experiment.py` | Experiments / Scores | 仅 L1 子集规则测量（`offline_replay_task` 回放 golden 输出 + `L1_EVALUATORS`，**无 LLM 依赖**），产生首条 experiment run；已有分数时自动跳过避免重复 |

运行时自动填充（无需初始化）：**Tracing / Generations**（业务 OTel trace 经 collector 双写 Tempo + Langfuse）、**Sessions / Users**（`enter_langfuse_run_trace` 标注 `user_id` / `session_id`，见 §3.5）、**Models**（LLM span 带 `provided_model_name` / input / output）。collector 已加 `filter/noise` 处理器过滤 `GET /health`、`fastapi.dependencies` 等框架噪音 span，避免业务根 trace 被空内容子 span 淹没。

手动重跑：`make eval-bootstrap-langfuse`（或 `bash scripts/bootstrap-langfuse.sh`）；设 `SKIP_LANGFUSE_BOOTSTRAP=1` 可跳过 `compose-up` 内的自动调用。样本数可由 `BOOTSTRAP_EXPERIMENT_SAMPLES`（默认 100）控制。

---

## 9. 内存上限保护机制（统一）

所有进程内缓存均设容量上限，超限按插入顺序（dict 保序）淘汰最旧记录，避免长期运行内存泄漏。各上限相互对齐：

| 缓存 | 上限常量 | 位置 |
|------|---------|------|
| OTel trace | `MAX_IN_MEMORY_TRACES = 2000` | `otel_tracer.py` |
| run 级指标 | `MAX_IN_MEMORY_RUN_METRICS = 2000` | `metrics.py` |
| histogram 样本 | `MAX_IN_MEMORY_HISTOGRAM_SAMPLES = 1000` | `metrics.py` |
| 延迟滑动窗口 | `window_size = 100` | `LatencyTracker` |
| SLO 违约历史 | `DEFAULT_BREACH_HISTORY_LIMIT = 2000` | `slo_tracker.py` |
| 评测结果（在线） | `MAX_IN_MEMORY_RUN_EVALUATIONS = 2000` | `evaluation/framework.py` |

> 评测侧的 token 配额 `token_governor._budgets`（`MAX_IN_MEMORY_BUDGETS=2000`）同样遵循该模式。统一 2000 上限使 trace → metrics → 评测取数的生命周期对齐：已结束 run 的数据在评测取数完成前由容量上限统一回收，不会被立即删除。

---

## 10. 降级策略（best-effort）

所有外部依赖均为 best-effort，任一不可达时静默降级，绝不阻断 run 主路径：

| 依赖 | 不可达时行为 |
|------|------------|
| OTel exporter | `otel_exporter="none"`（默认）或 exporter 初始化失败 → 仅内存保留 span，不导出；`console` 模式打印到控制台 |
| Langfuse | span / score 镜像跳过，内存 trace 与本地 `latest.json` 缓存仍可用 |
| LLM gateway | L2 LLM-Judge 自动 SKIPPED 走 L1 规则兜底，保证默认模式全绿 |
| OTel 取数（评测 adapter） | `auditability` / `latency` / `token_cost` 任一数据源缺失时该维度静默跳过 |

保证：**默认零外部依赖模式下，系统可启动、run 可执行、L1 评测全绿可复现**。

---

## 11. 关键配置开关

| 配置 | 默认 | 位置 | 说明 |
|------|------|------|------|
| `otel_exporter` | `"none"` | `engine/config/settings.py` | exporter 类型：`none` / `console` / `otlp` / `jaeger`；为 `otlp` 时由 `OpenTelemetrySetup.setup()` 初始化全链路 |
| `otel_step_span_export` | `true` | `settings.py` | 是否导出 step 级 span |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://localhost:4317` | 环境变量 | OTLP 接收端（otel-collector） |
| `OTEL_SERVICE_NAME` | `agentportcore` | 环境变量 | service.name 资源属性 |
| `langfuse_enabled` | `true` | `settings.py` | Langfuse 集成总开关 |
| `langfuse_base_url` | `http://localhost:3001` | `settings.py` | Langfuse 访问基址 |
| `langfuse_project_id` | `None` | `settings.py` | 用于生成 trace deep link；未配置时回退列表查询 |
| `grafana_base_url` | `http://localhost:3000` | `settings.py` | 生成 Tempo trace 跳转链接 |
| `a2a_trace_context_enabled` | `true` | `settings.py` | A2A traceparent 跨节点传播 |
| `enable_otel_full_chain_trace` | — | `settings.py` | 全链路追踪开关 |
| `auto_eval_otel_enabled` | `true` | `settings.py` | run 结束自动触发 `auditability` / `latency` / `token_cost` 在线评测（见 §13） |

---

## 12. 启动流程

`engine/server/startup/observability.py` 在服务启动时初始化：

1. 读取配置，确定 `otel_exporter` 模式（none / console / otlp / jaeger）。
2. `OpenTelemetrySetup.setup(app)`（`engine/infrastructure/observability/otel_tracer.py`）：`otel_exporter=otlp` 时初始化 TracerProvider + OTLP exporter + FastAPI / SQLAlchemy 自动埋点；ImportError 或异常时返回 `False` 静默降级，回退到 `tracer.initialize()` 内存模式。
3. 初始化 Langfuse 客户端（`langfuse_enabled` 控制）。
4. `ensure_metrics()` 注册 Prometheus 指标到全局 Registry。

---

## 13. 与评测体系的关系（桥梁）

本体系是 trace / metrics 的**生产者**，评测体系是部分维度的**消费者**，两者经两座桥梁互通，但不反向依赖（`evaluation` 包不 import engine）：

### 桥梁 1：`eval_trace_collector` 取数 → 评测 adapter 维度在线评分

- `engine/infrastructure/observability/eval_trace_collector.py` 的 `build_adapter_raw(run_id)` 按 run_id 从进程内 `tracer` / `metrics` / `token_governor` 采集 adapter 原始数据。
- 经 `eval_engine.set_adapter_raw_collector` 注入到评测引擎（依赖倒置：评测定义 collector 接口，engine 注入实现）。
- 由 `run_executor` 在 run 结束（`RunTraceContext` 退出、run 根 span 已 end）后自动调用 `eval_engine.evaluate_run_otel(run_id)`，受 `auto_eval_otel_enabled`（默认 `true`）控制。
- 仅覆盖 OTel 取数的 `auditability` / `latency` / `token_cost` 三维度，不触发 L1 规则 / L2 LLM-Judge（L2 为夜间非阻塞）。
- 各维度取数口径与六层契约校验规则详见 [EVALUATION.md §6 OpenTelemetry 条目](./EVALUATION.md)。
- 去重：`evaluate_run_otel` 镜像成功后标记该 run；运维后续手动对同一 run 调用 `evaluate_run` 时，跳过三个 adapter 维度的重复发射，避免 Langfuse 看板聚合被重复 score 污染。

### 桥梁 2：Langfuse 共享数据平面

- 追踪侧镜像 LLM span，评测侧镜像 17 维 score，二者通过同一 `run_id` 关联。
- 评测的漂移检测（`drift.py`，近 24h vs 前 24h z-score，`|z|≥2.0`）与回归基线均从 Langfuse 拉取（详见 [EVALUATION.md §7](./EVALUATION.md)）。

### 单向依赖保证

`evaluation` 包（能力评分内核）**不反向依赖** `engine`：评测通过 `PipelineHooks` / `set_l2_verifier` / `set_adapter_raw_collector` 注入实现解耦。`engine` 依赖 `evaluation`（消费评分能力），但 `evaluation` 只依赖 `contracts` / `shared`。追踪的取数器由 engine 侧实现并注入，保证内核包可独立测试与复现。