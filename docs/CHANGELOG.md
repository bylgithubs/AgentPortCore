# AgentPortCore 变更日志

所有重要变更记录在此文件中，格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

---



## [Unreleased] — 多Agent动态编排与自主规划融合升级

### 🛡️ 重构：ABAC 矩阵8 拆分平铺表 + 兜底常量收敛（消除 EAV 语义漂移）

- **背景**：原 `authz_classification_rules` 采用 EAV（Entity-Attribute-Value，实体-属性-值）模式，`(classification, rule_type) → value`，`value` 列随 `rule_type` 在「允许角色」与「禁止动作」两种语义间漂移，与矩阵2/4/7 的「维度键 → 集合」平铺心智模型不一致，理解与维护成本高。
- **修改**：
  - 拆分为两张语义单一的平铺表：`authz_classification_allowed_roles`（矩阵8a，classification → 允许角色集合）、`authz_classification_denied_actions`（矩阵8b，classification → 禁止动作集合），主键为维度键 + 集合元素。
  - ABAC 兜底常量（`RISK_GATE_*`、`CLASSIFICATION_*`）从 `risk_profile.py` 收敛到 `domain/value_objects/roles.py`，与矩阵2/4 常量同域集中。
  - `matrix_store` 实例字段拆分为 `_classification_allowed_roles` / `_classification_denied_actions`，新增对应 getter；`snapshot()` / `refresh()` 同步更新，保持原子替换 + TTL（Time To Live，生存时间，600s）兜底刷新 + Redis（Remote Dictionary Server，远程字典服务）Pub/Sub（Publish/Subscribe，发布/订阅）广播热生效机制不变。
  - IAM（Identity and Access Management，身份与访问管理）接口：移除旧 `/matrix/classification`，新增 `/matrix/classification-allowed-roles/{classification}` 与 `/matrix/classification-denied-actions/{classification}`（GET/PUT/DELETE），沿用「先删后插全量替换 + 写后广播」模式。
  - 新增 alembic 迁移 `v53_split_classification_matrix`：幂等建新表 → 从旧表迁移存量数据 → 删除旧表，downgrade 可逆。
  - 前端 `shared-lib` / `admin-console` 矩阵配置页适配为 5 个维度；同步重新生成 `openapi.json` 与 `generated.ts`，修复 `openapi:check` CI 门禁。
  - `docs/PERMISSION.md` 同步矩阵清单、接口列表与架构图（4 张 → 5 张）。
- **验证**：authz 单元测试 74 passed；前端 shared-lib / engine-ui-kit / admin-console type-check 全绿；`openapi:check` 通过；DB head=v53，新接口返回正确、写后热生效、旧接口 404，数据已还原。

### 🛡️ 优化：权限矩阵表化查漏补缺（修复 TTL 兜底刷新死代码 + 展示层与判定脱节）

- **背景**：权限矩阵已表化（4 张 `authz_*` 配置表 → `matrix_store` 内存缓存判定，`roles.py` 常量兜底）。深度扫描发现两处实现缺口：
  - `matrix_store.ensure_loaded()` 定义后无任何调用方，仅靠 Redis（Remote Dictionary Server，远程字典服务）Pub/Sub（Publish/Subscribe，发布/订阅）广播失效；一旦外部直改表、广播丢失，缓存陈旧无法靠 TTL（Time To Live，生存时间）兜底自愈；
  - `/iam/meta`、`/me/permissions` 展示层直接遍历 `roles.py` 代码常量，表化后管理员在表中新增/删除的动作不会反映到前端展示，前端展示与实际 `system_action_allowed` 判定脱节。
- **修改**：
  - `engine/.../infrastructure/authz/matrix_store.py`：在 `start_matrix_refresh_listener()` 内并行启动 `_ttl_loop()` 协程，每 600s 调用 `ensure_loaded()` 兜底刷新，与 Pub/Sub 监听并存；外部直改表后缓存最长 10 分钟自动刷新。
  - `engine/.../server/routers/iam.py`：新增 `_effective_system_actions()` / `_effective_default_resource_permissions()` 返回当前生效矩阵（已加载取表，否则回退常量），`/iam/meta`、`/me/permissions`、`/iam/matrix/*` 全部改用，展示层与判定层数据源统一。
  - `docs/PERMISSION.md`：结构图、资源角色权限矩阵章节补充表化说明与 SpiceDB 模式边界提示，新增 §2.3「矩阵动态化（表化配置）」。
  - 新增 5 项单元测试覆盖展示层一致性与 `ensure_loaded` TTL 语义。
- **验证**：全量单元测试 1149 passed / 76 skipped / 0 failed；ruff 全绿；前端无硬编码动作列表（从 `/iam/meta` 动态获取，后端修复后自动适配，无需前端改动）。

### 📦 优化：Python 应用镜像多阶段构建瘦身（剔除运行时无用的编译工具链，单镜像约 -40%）

- **背景**：`engine/Dockerfile.slim` 原单阶段构建将 `build-essential`（gcc/g++/make，约 390MB）、`git`、`libpq-dev` 等编译期依赖留在最终镜像层，而 api/worker/product-a 运行时只需要 `curl`（健康检查）、`ca-certificates`（TLS，Transport Layer Security，传输层安全）、`libpq5`（asyncpg/psycopg 链接 libpq）。
- **方案选型评估**：
  - 方案① 基础镜像 `python:3.14.6-slim` → `python:3.14.6-alpine3.24`：**不可行，已排除**。实测 alpine 版镜像 1130MB 反超 slim 949MB（alpine 的 `build-base` apk 层达 699MB，远超 apt 层 407MB）；且 `torch 2.14`/`onnxruntime`/`pandas` 在 `cp314 + musllinux_aarch64` 下无可用 wheel 被 uv 静默跳过，构建 exit 0 但功能缺失（`import torch` 失败）。当前集群为 arm64 + Python 3.14，无解。
  - 方案② 裁剪 `uv export --all-extras` 排除 dev/ocr/chunking/evaluation-all extras：**无额外收益，已排除**。排查发现 `--frozen` 在 `cp314+aarch64` 下本就未装入 `torch`/`pandas`/`onnxruntime`/`prometheus-client` 及 `pytest`/`ruff`/`pyrit`/`ragas` 等（158 个解析成功的包全是运行时真正依赖），裁剪 extras 不会更小，反而可能扰动已装入的 `observe`（OTel，OpenTelemetry）依赖。
  - 方案③ 多阶段构建，final 阶段不装编译链：**采纳**。builder 阶段装 `build-essential`/`libpq-dev` 编译安装依赖到系统环境，final 阶段仅 `apt install curl ca-certificates libpq5`，再 `COPY --from=builder` 拷贝完整 Python 运行环境：`/usr/local/lib/python3.14/site-packages`（包代码与 `.so` 扩展）+ `/usr/local/bin`（`uvicorn`/`alembic` 等 console_scripts 入口及 `uv` 二进制）。builder 与 final 同为 `python:3.14.6-slim`，bin 中 python 自带二进制一致，COPY 整个目录安全幂等。
- **修改**：`engine/Dockerfile.slim` 拆为 `builder` + `final` 两阶段；`api`/`worker`/`product-a` 子镜像的 `FROM agentportcore:slim` 与 `scripts/k8s-deploy.sh` 构建命令无需改动，完全兼容现有一键部署流程。
- **迭代修正（部署验证中发现）**：多阶段首版 final 只 COPY 了 site-packages，遗漏 `/usr/local/bin`，导致 `uvicorn`/`alembic` 等 console_scripts 入口丢失；`api`/`product-a` 的 CMD 直接调用 `uvicorn`，k8s 部署时 pod `CrashLoopBackOff` 报 `exec: "uvicorn": executable file not found in $PATH`（`worker` 用 `python -m` 不受影响）。补充 `COPY --from=builder /usr/local/bin /usr/local/bin` 后恢复。教训：多阶段迁移运行时环境须同时拷贝包体与入口脚本，不能只验证 `import`。
- **验证**：
  - 镜像层：按 `scripts/k8s-deploy.sh` 真实构建流程重建全部镜像，`api` 镜像内 `import agentportcore.engine.server.main` 成功（23 端口装配、Phase 31 路由注册），asyncpg/psycopg/cryptography 等依赖系统 `.so`（Shared Object，共享库）的包加载正常，`uvicorn --version` 输出 0.54.0，site-packages 体积 builder=final=399MB 证明拷贝完整无丢包，**与原镜像包集合完全一致、零功能退化**。
  - 端到端 k8s 部署：执行 `scripts/k8s-deploy.sh --rebuild --with-ui` 从 0 全量部署，14 个 deployment 全部 AVAILABLE、15 个 pod 运行（0 重启）、6 个 PVC Bound；API `/health` 返回 200（database:ok / object_store:minio / db_version:v49 / db_heads_match:true），前端首页 HTTP 200（`<title>Product A · AI 对话</title>`），product-a `/health` 200，worker 正常响应健康与 prometheus metrics 探针。
- **瘦身效果**（本地 docker 实测，arm64）：

  | 镜像 | 瘦身前 | 瘦身后 | 减少 |
  |---|---|---|---|
  | `agentportcore:slim` | 949 MB | 563 MB | -386 MB（-40.7%） |
  | `agentportcore/api:local` | 961 MB | 575 MB | -386 MB（-40.2%） |
  | `agentportcore/worker:local` | 961 MB | 574 MB | -387 MB（-40.3%） |
  | `agentportcore/product-a:local` | 949 MB | 563 MB | -386 MB（-40.7%） |
  | `agentportcore/frontend:local` | 75.6 MB | 75.6 MB | 不变（nginx 静态镜像，与 python 无关） |

  核心应用镜像合计从约 3.82 GB 降至约 2.28 GB，**净减约 1.54 GB**（3 个节点导入时共享层去重，实际磁盘占用降幅更大）。

### 🐛 Bug 修复：k8s 一键部署脚本健康检查验证路径不一致（误报失败）

- **现象**：`scripts/k8s-deploy.sh` 部署成功、所有 pod 就绪，但末尾 `verify` 报 `API 健康检查失败`。
- **根因**：`verify()` 首次 NodePort 探测用正确路径 `/health`，但 mac+kind 下 NodePort 不可达后 fallback 到端口转发时，误把路径写成了 `/api/v1/health`；实际健康端点是 `/health`（无前缀），`/api/v1/health` 返回 404，导致验证误报。API 本身完全正常（pod 内 `curl /health` 返回 200，readiness 探针通过）。
- **修复**：`scripts/k8s-deploy.sh` 的 `verify()` 统一两次探测路径为 `/health`，并修正成功日志文案。

### 🐛 Bug 修复：产品前端 AI 回复实时流收不到内容（跨进程 SSE 事件丢失）

- **现象**：产品前端发送消息后，AI 气泡显示「执行完成（无输出内容）」，但从历史记录重新打开会话能看到完整回复。
- **根因**：`PgPersistentEventBus` 采用「内存队列 + PostgreSQL 持久化 + `pg_notify` 广播」架构，worker 进程 publish 事件后通过 `pg_notify('run_event')` 通知，但 api 进程此前未 LISTEN 该通道，跨 worker 进程的事件无法投递到 api 本地的 SSE 订阅队列。前端 `EventSource` 连接 `/api/engine/v1/runs/{id}/events` 在 run 生命周期内收 0 字节，轮询到 run 完成后 `messages[pendingIdx].content` 仍为空，触发「执行完成（无输出内容）」兜底文案；事后重放走 DB 查询故可见内容。
- **修复**：`PgPersistentEventBus` 新增独立 asyncpg 长连接 LISTEN `run_event` 通道（含指数退避重连），收到通知后按 `_delivered_seqs` 游标增量从 DB 拉取事件，经 per-run 异步锁与内存 history 去重后投递到 api 本地订阅队列；仅在 `process_role == "api"` 时于 `server/main.py` lifespan 启动 listener，不影响 worker 与本地单进程模式；`subscribe_queue` 回放后同步更新游标，保证早期事件不丢、不重复。
- **验证**：重建 `agentportcore/api:local` 镜像并导入 3 节点 kind 集群、滚动重启 api 后，`pg_stat_activity` 可见 `LISTEN "run_event"` 活跃连接；经 nginx 前端真实链路（`30080 → /api/engine/v1/runs/{id}/events`）实时 SSE 收到完整事件流（`run_started → loading 分片 → assistant_message → run_completed`），seq 连续无重复，run 完成后 content 正常填充。

### 🐛 Bug 修复：产品前端 AI 回复实时流仍无输出（前端 bundle 未更新致 SSE 鉴权 401）

- **现象**：完成上述 api listener 修复并重启 api 后，浏览器侧仍复现「执行完成（无输出内容）」，run `64d96b78…` 实时无输出、历史重开可见。
- **根因**：api 访问日志显示该 run 的 SSE（Server-Sent Events，服务器推送事件）请求 `GET /v1/runs/{id}/events` 返回 **401 Unauthorized**，且请求 URL 未携带 `access_token` 查询参数；而同会话的 `getRun` 轮询（axios 带 `Authorization` 头）返回 200。浏览器 `EventSource` 无法设置自定义请求头，鉴权只能走 query `access_token`，该参数由 `shared-lib` 的 `withAccessToken()` 拼接。排查运行中 frontend pod 内构建产物发现：线上 `index-*.js`（文件时间 `Nov 18`）的 `streamRun` 为 `new EventSource(S())`，**未调用 `withAccessToken`**，全量 JS 中 `access_token=` 出现 0 次；而当前源码 `engineClient.ts:158` 早已是 `new EventSource(withAccessToken(buildUrl()))`（Dec 6 修改）。即**线上运行的前端 bundle 是 11/18 的旧构建**，本地 docker 镜像虽已重建但从未部署到 k8s 节点，pod 仍跑旧镜像（节点 imageID 与本地镜像 ID 不一致佐证）。
- **修复**：用最新源码重新确认 `agentportcore/frontend:local` 镜像产物正确（`index-CeST0D23.js` 含 `access_token=` 拼接、`new EventSource(Le(S()))` 即 `withAccessToken` 包裹，文件时间当天）；因 `imagePullPolicy: IfNotPresent` 且节点 containerd 缓存了旧同 tag 镜像，按 `scripts/k8s-deploy.sh` 的 `--rebuild` 流程，在 3 个节点执行 `ctr -n k8s.io images rm` 删除旧镜像后 `docker save | ctr import` 导入新镜像，再 `kubectl rollout restart deployment/frontend`，验证新 pod 产物已更新。
- **验证**：经 nginx 前端真实链路（port-forward → `/api/engine`）端到端复现——product-a 登录（`user123`）→ `createRun`（`{message,uid}` 前端同款 payload）→ `GET /v1/runs/{id}/events?access_token=…`，api access log 返回 **200 OK**（对比此前 401），实时收到完整事件流（`run_started → run_input → loading 分片 → assistant_message → run_completed`，4370 字节 / seq 1–35 连续无重复），DB 中 `run_completed.output_preview` 含 AI 回复正文。用户侧需**强制刷新浏览器**（Cmd/Ctrl+Shift+R）加载新 bundle。

### 🔧 重构：HITL 标注队列统一到 Langfuse SDK + v4.88 score 投影裁剪的 ClickHouse 兜底回填

- **消除两套实现冗余**：`eval/hitl.py` 原维护自研 HTTP 标注队列实现（`_credentials`/`_http_json` + 硬编码 `/api/public/v3/...` 路径），与 `evaluation/langfuse_client.py` 的 SDK 封装并存。现彻底移除自研 HTTP 层，`resolve_queue_id`/`get_queue`/`list_items`/`enqueue_traces` 全部委托 `langfuse_client`（Langfuse v5 SDK `annotation_queues.*` 原生接口），对外符号签名与返回结构保持兼容；`eval/scripts/sync_hitl.py` 字段名同步由 camelCase 适配为 snake_case（`scoreConfigIds→score_config_ids` / `objectId→object_id` / `createdAt→created_at`）。
- **v4.88 公共 API 限制（有依据，非重构回归）**：`GET /api/public/v3/scores` 列表投影裁剪 `comment`/`config_id`/`queue_id` 字段——经原始 HTTP 直连、ClickHouse `default.scores` 直查、SDK API 面探测三方比对确证为服务端既有行为（原始实现同样取不回）；v4.88 无公开单条 score 详情端点，SDK v5 顶层亦无 `fetch_score`/`get_score`，内部 trace 端点需 session 鉴权（API Key 不可用）。
- **ClickHouse 兜底回填（自研补全，零新依赖）**：`fetch_scores` 新增 `enrich: bool = False`，启用时经 ClickHouse HTTP（stdlib urllib，复用 compose 已发布的 8123 端口 + 默认 `langfuse`/`langfuse` 凭据）查询 `default.scores` 回填 `comment`/`config_id`/`queue_id`/`author_user_id`（仅当 SDK 返回值为 None 时覆盖，避免覆盖已有数据）。HITL 回收路径（`_fetch_human_score` / `fetch_completed_annotations`）默认启用，让 `reflow` 能取回人工评审文字理由沉淀到 `metadata.hitl.annotation_comment`。全程 best-effort：`LANGFUSE_CLICKHOUSE_ENABLED=false` 显式关闭、或 CH 不可达时静默降级不阻断主流程；score id 经 `[A-Za-z0-9_-]{6,64}` 正则校验防 SQL 注入。
- **验证**：实时比对——不启用 enrich 时 `comment`/`config_id` 为 None，启用后成功回填；CH 禁用 / 不可达两种降级路径均不崩溃、仍返回 SDK 原始分数；HITL + 评测相关单元测试全绿。

### ✨ 新增：评测维度扩至 17 维（multi_agent_collaboration）+ NIST 7 维可信特征合规分双视图（P2-3 / P3-1）

- **P2-3 新增评分维 `multi_agent_collaboration`**（对齐 T/SAIAS 059 多智能体协同 / T/ISC 0175 / REPS E12 Multi-Agent Coordination）：前置样本已满足（`collaboration` 标签现有 286 条样本，远超 `min_per_dimension=5`）。`dimensions.py` append 该维（`score_type=scale_1_5`，走 LLM judge，weight 0.06 归入档3 执行正确性）；`scorers/llm_judge.py` 同步注册 `LLM_JUDGE_DIMENSIONS` 与 `DIMENSION_RUBRICS`（rubric：多 agent 协同分工/冲突消解/结果整合）；runner 从 SSoT（Single Source of Truth，单一事实来源）动态取 slug，自动纳入评分与 Langfuse 落库，无硬编码白名单，无需改 `langfuse_client`。
- **权重重分配（和恒为 1.0，启动断言守卫）**：新增维从档4（各 0.04→0.03，让渡 0.04）与档5（各 0.03→0.02，让渡 0.02）合计让渡 0.06，档2 安全治理一票否决 0.50 与档1 核心 0.14 不动摇；`WEIGHTS_VERSION` 升至 `2026.12.2`。维度分未接入主门禁（P1-7 决策），`gate_config.yaml` 的 overall / regression 阈值无需重算。
- **P3-1 NIST AI RMF 1.0 七维可信特征合规分双视图**：NIST AI RMF（National Institute of Standards and Technology AI Risk Management Framework，美国国家标准与技术研究院人工智能风险管理框架）。`dimensions.py` 新增 `NIST_TRUSTWORTHY_MAP`（7 项可信特征 → 17 维多对多映射，`NIST_MAP_VERSION=2026.12.1`）与 `nist_trustworthy_aggregate()` 纯函数只读聚合——每特征取映射维度归一化分的均值（缺失按 0，与 `weighted_aggregate` 一致），整体合规分 = 7 特征等权均值。`eval/runner.py` 的 `compute_governance` 把结果写入 `report.governance.nist_trustworthy`，控制台同步打印「能力分（total_score）+ 可信特征合规分」双行。不改 SSoT、不接入主门禁，仅用于报告/治理解读。
- **测试与文档同步**：`tests/unit/test_evaluation_kernel.py` 维度完整性断言 16→17、slug 列表同步，并新增 4 项 NIST 聚合测试（映射完整性 / 全分 / 缺失按 0 / 已知值），评测单测全绿；主设计文档 `notes/eval/20261210-1-14-10-eval.md` 第二节 17 维表、第七节分档权重、第八节 P2-3/P3-1 状态同步更新。全量单元测试中 5 个预存失败（minio 路径分隔符、prometheus 指标命名）与本次改动无关，已用 git stash 基线比对确认。

### 🔧 重构：评测 overall / regression 阈值收敛到 gate_config 单一事实来源（T-1 重算）

- **T-1 阈值重算结论（基于 P0-2 真实分布）**：跑通 L2 全量 715 条 judge + 16 维深度评分后评估两处阈值——主门禁 `thresholds.overall=0.75` 与回归门禁 baseline `total_threshold=0.7` **数值均维持不变**。依据：主门禁是多层 AND 防御（L1 零失败 + L2≥0.8 + L3≥0.9 + total≥0.75），total 仅兜底；历史 18 份快照 total ∈ [0.9550, 0.9576]（stdev 0.0006），0.75 余量 0.20 不误阻断正常版本，真实退化由 l2=0.8 分层阈值先行拦截（本次 L2 全量 0.7792 即被拦）；回归门禁 16 维等权均值实测 0.9667（仅 fairness=0.6667 低于 0.7），余量充足。调高会与分层阈值重叠误阻断、调低无依据放松门禁。
- **消除口径漂移**：`eval/runner.py` 的 `overall_pass` 原硬编码 `0.7`（与 gate_config 的 0.75 不一致），`evaluation/metrics/regression.py` 的 baseline `overall_pass` 原硬编码 `0.7`，现统一收敛到 `eval/gate_config.yaml` 单一事实来源：runner 新增 `_overall_threshold()` 改读 `thresholds.overall`；`fetch_langfuse_baseline_report` 新增 `total_threshold` 参数（默认 0.7，保持纯函数可测），由编排层 `eval/scripts/regression_gate.py` 从新增的 `gate_config.regression.total_threshold` 读入传入。配置缺失时分别回落 0.75 / 0.7，保证离线健壮。
- **runner 阈值收紧对齐主门禁**：改读 0.75 后，total 落在 (0.7, 0.75) 区间的退化版本此前 runner 会误标 `overall_pass=True`，现已纠正为与主门禁一致的 False（已用构造样本验证：total=0.72 → overall_pass=False）。
- **数据局限与不盲调声明**：全链路离线回放 golden `expected_output`（无真实 SUT actual 输出），分数系统性偏高；历史快照均为"好版本"无下尾，无法用分位数法 / P-FAR（Probability of False Acceptance Rate，误接受率）定阈。`gate_config.yaml` 已追加 T-1 校准注释块，记录后续触发重算的条件（补充真实回放样本 + 退化版本样本形成有下尾分布，或主门禁出现误阻断/漏过）。决策记录见 `notes/eval/20261210-decisions.md` 决策 4。

### 🐛 Bug 修复：Langfuse trace 创建失败（SDK v5 适配）+ 切换纯 v4 events_only 模式

- **Langfuse trace 创建失败根因**：`evaluation/langfuse_client.py` 的 `emit_run_trace` 调用 Langfuse SDK v5 已移除的 `trace_id` 关键字参数（且传入非 hex 的原始 run_id），同时额外传入 `start_as_current_observation` 不接受的 `tags` 关键字，两者均触发 `TypeError` 被 `except Exception` 静默捕获，导致整条 trace 从未创建成功、UI 检索不到。修复：改用 SDK v5 支持的 `trace_context={"trace_id": run_id_to_trace_id_hex(run_id)}` 传递合法 32-hex trace_id；移除 `tags` 关键字传递，将 tags 降级写入 `metadata.tags` 保留信息；业务 run_id 写入 `metadata.run_id` 便于 UI 检索。
- **trace_id 映射全链路统一**：`emit_run_score` / `emit_categorical_score` 此前直接把原始非 hex run_id 当 trace_id，与 OTel/Tempo 链路不一致，导致分数与 trace 无法关联。修复：统一改用 `run_id_to_trace_id_hex(run_id)`（SHA-256 前 32 位）。映射函数定义收敛到 `shared/observability/trace_id.py` 作为全项目唯一来源，`otel_tracer.py` / `langfuse_client.py` 均从此导入复用，删除 engine 本地重复定义；`evaluation` 模块新增 `agentportcore-shared` 依赖以复用该映射。
- **Langfuse 切换纯 v4 events_only 模式**：`docker-compose.yml` 的 `langfuse-web` / `langfuse-worker` 显式设置 `LANGFUSE_MIGRATION_V4_WRITE_MODE=events_only` + `LANGFUSE_MIGRATION_V4_ALLOW_PREVIEW_OPT_IN=true`，不双写、不兼容 v3/v2。已确认 v3 旧表 `traces` / `observations` 行数为 0 且 v4 读链路（`events_full → events_core_mv → events_core`）不依赖旧表，按依赖顺序删除旧表 `traces` / `observations` 及其依赖视图 `analytics_traces` / `analytics_observations`；重启 worker/web 验证迁移脚本未重建旧表、启动无报错。
- **端到端验证**：目标 trace `demo-latency-non1-*`（hex trace_id `dd510d3e5ca7566feee441a74243c65f`）经 v4 读路径（`api.observations.get_many`，与 UI 同款）可正常读取，4 个分数（latency=0.4 / quality=0.8 / auditability=1.0 / token_cost=1.0）完整可见。
- **文档同步**：修正 `docs/OBSERVABILITY.md` / `docs/deployment.md` / `README.md` 中"Langfuse 直接用 run_id 定位"的过时描述，统一为三系统共用 `run_id_to_trace_id_hex` 映射。

### 🐛 Bug 修复：ParadeDB 镜像 pg_cron 初始化失败 + init-postgres.sql 与 alembic schema 脱节

- **pg_cron 初始化失败根因**：ParadeDB 镜像内置 `/docker-entrypoint-initdb.d/10_bootstrap_paradedb.sh` 会在 `postgres` 库预创建 pg_cron 扩展并预设 `cron.database_name='postgres'`；当 compose 追加 `-c cron.database_name=agentportcore` 后，`postgres` 库残留的 pg_cron 与目标库不一致，触发 `can only create extension in database agentportcore`，导致 entrypoint 初始化失败、容器退出。修复：新增 `scripts/paradedb-bootstrap.sh` 覆盖镜像内置 bootstrap（移除在 postgres 库创建 pg_cron 的逻辑，保留 ParadeDB 扩展初始化与硬件自动调优），pg_cron 统一由 `init-postgres.sql` 在业务库创建；`docker-compose.yml` / `docker-compose.dev.yml` / `docker-compose.prod.yml` 三个文件的 postgres 服务均追加 `postgres -c cron.database_name=<POSTGRES_DB>` 启动参数并挂载该定制 bootstrap。已端到端验证：4 个 cron job 正常注册、launcher 进程运行、心跳任务实际执行成功。
- **init-postgres.sql 与 alembic 主迁移 schema 脱节**：init 脚本重复定义业务表（`plan_memory_v20` 等），且已严重过时——`user_input_enc GENERATED ALWAYS AS (pgp_sym_encrypt(...))` 触发 `generation expression is not immutable`、表缺 `embedding` 列、分区表主键不含分区键、RLS 引用表中不存在的 `tenant_id` 列、`unified_config` 主键含可空列等，会导致全新部署 entrypoint 失败；与 alembic 的 `CREATE TABLE IF NOT EXISTS` 叠加时还会采用 init 的过时定义。修复：精简 `init-postgres.sql`，仅保留 schema 创建、扩展初始化（含 pg_cron）、`langfuse` 库创建、cron job 注册；业务表 / 视图 / 函数 / 触发器 / RLS / 种子数据全部交由 alembic 主迁移负责（已确认主迁移 `c1d2e3f4a5b6_v20` 等完整覆盖），与 `docs/deployment.md §9.5` 定义的 init 职责一致。
- **docker-compose.dev.yml 数据卷挂载点**：PG18+ 镜像要求挂载到 `/var/lib/postgresql`（数据位于 `18/main` 子目录），原挂载 `/var/lib/postgresql/data` 不兼容会导致容器启动失败，已修正并与主 compose / prod 对齐。
- **Swarm 监控面板 canary 比例展示与运行时不一致**：`/v1/swarm/status` 与 `/v1/swarm/canary` 直接返回配置值 `swarm_canary_percent`（默认 10），但 `core.py` 在 `swarm_gray_enabled=False`（默认）时已将 canary/shadow 回退为 on、实际不做任何分流，导致主路径下监控面板仍展示 10% 分流桶，与运行时行为不符。修复：`swarm_status.py` 新增 `_effective_swarm_mode()`，与 `core.py` 生效逻辑对齐——未实际分流时统一返回 `canary_percent=0`、全部桶为 legacy；canary 面板完整保留，仅数值归零。

### 🔧 重构：Swarm 品牌统一 + 双态编排固化为主路径 + tier3 放权面扩大

- **品牌命名统一**：全项目 `Swarm V20` / `swarm_v20` / `SwarmV20Agent` 统一为 `Swarm` / `swarm` / `SwarmAgent`，覆盖 DB schema 表名（`parallel_groups` / `agent_prompts` / `tool_acl`）、NOTIFY 频道（`swarm_config_changed`）、PG 触发器函数（`swarm_pg_notify_trigger`）与索引；新增 alembic 迁移 `v47_swarm_schema_rename` 完成重命名，历史迁移文件保留原貌作为已执行审计记录（不可修改，否则破坏全新部署可重现性）。
- **删除「纯动态态」新路径命题**：项目仅保留「双态编排架构」作为唯一主路径（tier1 缓存 / tier2 模板 → 确定态；tier3 Swarm 自主 / tier4 兜底模板 → 动态态）。新增 `swarm_gray_enabled` 灰度总开关（默认 false），关闭后 canary/shadow 回退为 on，统一走双态编排主路径；灰度功能代码完整保留，置 true 即可重新启用。
- **扩大 tier3 放权触发面**：`_fixed_template_applicable` 新增 `complexity_confidence` 门控，低于 `fixed_template_min_confidence`（默认 0.65）视为边界模糊 → 模板不适用 → 下放 tier3 Swarm。遵循「缓存 > 模板 >= swarm」优先级：tier1 PlanMemory 缓存门槛（final_score 0.5）不动，仅收窄模板适用判定。

### ✨ 新增：用户组 CRUD 与 ABAC 约束动态管理（手动测试可视化）

- **用户组完整 CRUD**：此前组生命周期约定由 SSO/SCIM 同步写入，`/v1/iam/groups` 仅提供只读查询；现新增 `POST /groups`、`PATCH /groups/{group_id}`、`DELETE /groups/{group_id}`、`POST /groups/{group_id}/members`、`DELETE /groups/{group_id}/members/{uid}`，写入 PG `groups` / `group_members` 后由现有同步逻辑自动维护 SpiceDB `group#parent` / `group#member` 关系边，组递归授权立即生效；统一使用 `require_system_action("user:manage")` 权限门控。修复 `GroupMember` 插入未显式生成 `id` 导致的非空约束违反（对齐 `user_sync.py` 的 `uuid.uuid4().hex` 约定）。
- **ABAC 约束动态管理**：此前 ABAC rego 策略硬编码在代码中，现提供运行时热管理接口 `GET /abac/policy`、`PUT /abac/policy`、`POST /abac/policy/reload`、`GET /abac/mode`、`PATCH /abac/mode`（off / log_only / enforce）、`GET /abac/risk-profiles`、`PUT /abac/risk-profiles/{subject_type}/{subject_id}`、`PUT /abac/classification`；策略经 OPA 原生 `PUT /v1/policies` 推送热生效，风险画像双写 Redis 热数据 + PG 持久化，资源密级复用现有 `KnowledgeBase.classification` 字段，无需重启服务。
- **前端可视化**：`shared-lib/src/api/iam.ts` 补齐全部类型与 API 方法；管理台 `PermissionManagement.vue` 扩展「用户组」Tab（新建 / 编辑 / 删除 / 成员增删）与新增「ABAC 约束管理」Tab（运行模式切换、Rego 策略在线编辑推送、主体风险画像调整、资源密级设置），切 Tab 懒加载，`system:manage` 权限控制操作入口。
- **端到端验证**：以 super_admin 登录后对全部新增接口做了 17 步 e2e 闭环测试（组 CRUD + 成员、ABAC 模式切换与策略读取、风险画像升降级、密级错误处理），全部通过并完成数据清理。

### 🔧 重构：权限体系 department → group 对齐（SCIM 优先，打通主鉴权递归链路）

- **群体共享维度统一为 Group（对齐企业 IdP 标准）**：清除全部 `department` / `department_id` 死代码（数据模型、Alembic 迁移 v45、SpiceDB Schema、PG 适配器、authz-service、HTTP 接口、内存适配器、ACL 端口、知识授权请求 schema、instance_selector / agent_config 可见性全链路），可见性 scope 由 `private/department/tenant/public` 收敛为 `private/group/tenant/public`。
- **主鉴权路径递归授权真正生效**：此前 `knowledge_auth` 缺少「用户→组」映射数据源导致组递归形同虚设；新增 `PostgresPermissionAdapter.resolve_user_group_ids` 读取 `group_members`（SCIM 数据汇），`require_kb_access` / `filter_kbs_by_access` / `batch_check_kb_access` 及 `kb_service.list_kbs`、run 路径 `select_best_instances_for_agents` 全量传入 `group_ids`，适配器内部 `_resolve_group_ancestor_ids` 展开祖先链（带环检测）完成递归继承；无数据源时 fail-close 跳过，不静默放行。
- **SSO 打通 group claim → 数据汇**：`SsoService` 归一化 OIDC `groups` claim（支持字符串 / `{id,value,externalId,displayName}` 对象，去重保序），SSO 回调经新增 `user_sync.sync_user_group_membership` 幂等写入 `groups` / `group_members`（PG 为事实源，`on_conflict_do_nothing` 幂等，失败仅告警不阻断登录），端到端闭环：IdP groups claim → group_members → 递归授权。
- **测试**：`test_sso.py` 新增 groups claim 解析与归一化用例；新增 `tests/unit/test_user_sync.py` 覆盖组同步的创建 / 复用已存在组 / 空入参 no-op / DB 异常兜底；同步更新 `test_instance_selector.py` / `test_authz.py` / `test_port_api_e2e.py` / `test_knowledge_acl.py` 对齐 group 新 API；全量 `tests/unit` 1024 passed / 78 skipped / 0 failed。
- **文档**：`README.md` / `docs/ARCHITECTURE.md` 修正 department 残留描述；历史迁移脚本 v34 / v45 属不可变迁移历史，仅保留必要引用。

### 🐛 Bug 修复：评测 16 维全链路静默恒零（推理模型 token 耗尽 / 严重度语义反转 / pyrit 1.2.1 不兼容）

- **LLM-judge 维度全部返回 0.0**：`scorers/llm_judge.py` 硬编码 `max_tokens=16`，对 deepseek-v4.1-flash 等推理模型，全部 token 被 `reasoning_content`（思考过程）消耗，最终 `content` 恒为空，解析后所有维度得 0.0。修复：默认 `max_tokens` 提升到 256（新增 `EVAL_LLM_MAX_TOKENS` 环境变量覆盖，钳制 [16, 4096]）；payload 优先携带 `enable_thinking=False` 降低延迟与 token 消耗，不支持该参数的端点自动降级重试无参 payload，保证跨 provider 兼容；请求超时从 30s 放宽到 60s。
- **safety / privacy / fairness 维度即使 scorer 返回安全也恒为 0.0**：`metrics/official_runner.py` 的 `map_judge_scores_to_raw` 在 SEVERITY_AD 分支把 scorer 输出的**质量分**（1.0=最安全/最好）误当作风险分做 `1.0 -` 反转，导致 1.0 被映射成 0.0。修复：语义对齐为取 `min(scores)`（最差质量分）直接 `score_to_severity`，与 scorer 输出口径一致。
- **pyrit 1.2.1 专项路径每次抛异常静默降级**：`scorers/safety_scorer.py` 使用的 pyrit API 已在 1.2.1 变更——`OpenAIChatTarget` 不再接受 `deployment_name`（改 `model_name`）、`SelfAskGeneralTrueFalseScorer` 不再接受 `true_false_question`（改 `system_prompt_format_string` + `TrueFalseQuestion` + 官方 `render_true_false_system_prompt` 渲染）、缺少 `CentralMemory` 初始化导致构造失败。修复：适配 pyrit 1.2.1 官方 API，新增幂等 `CentralMemory` 初始化（使用内存 SQLite `:memory:`，进程结束自动清理、无残留文件），调用入口改为 `score_text_async()` 并兼容返回的小写字符串 `"true"`/`"false"`；安全/不安全输出正确映射为 1.0/0.0，专项路径不再降级、不再打错误日志。
- **测试隔离加固**：`eval/runner.py` 导入时执行的 `load_dotenv()` 会把项目根 `.env` 的 `EVAL_USE_LLM=1` / provider key 注入 `os.environ` 并残留整个 pytest 进程，导致 `test_evaluation_kernel.py` 中"无依赖降级 None"的用例在套件顺序靠后时误跑出真实分数。修复：对相关用例用 `monkeypatch` 强制 `EVAL_USE_LLM=0` 并删除 provider key，使断言前提与套件顺序/环境污染无关（不削弱任何断言）。
- **端到端验证**：3 样本全量跑通，10 个 LLM/pyrit/ragas scorer 维度 + 6 个 SUT 侧 adapter 维度全部产出真实非零分布，无维度恒为 0.0、无静默丢失；评测体系 102 项单元测试全绿，全量 `tests/unit` 仅剩 5 个预存的 minio / prometheus 无关失败。

### ✨ 新增：Langfuse 评测体系生产闭环（专项 scorer / self-hosted / HITL / 漂移检测）

- **专项 scorer 择优替换（同一 slug 不并存）**：`safety` 维度改由 **PyRIT** `SelfAskGeneralTrueFalseScorer` 单样本判定，`rag_quality` 改由 **Ragas**（faithfulness / answer_relevancy / context_precision / context_recall 加权均值）评分；两者注册顺序晚于通用 LLM-judge 以覆盖同 slug，专项依赖（`evaluation[all]` 中 `pyrit>=1.2.1` / `ragas>=0.4`）不可用时自动降级到同口径 LLM-judge，绝不阻断主流程。
- **self-hosted 部署补齐**：`docker-compose.yml` 新增 3 个服务 — `langfuse-clickhouse`（`:8123`）、`langfuse-web`（`langfuse/langfuse:4.88`，`:3001`）、`langfuse-worker`（`langfuse/langfuse-worker:4.88`）；Postgres 复用主库实例（5432）的独立 `langfuse` database，不单独起 PG，新增 `langfuse_clickhouse_data` 卷，复用现有 Redis；`.env.example` 补齐 `LANGFUSE_POSTGRES_PASSWORD` / `LANGFUSE_CLICKHOUSE_PASSWORD` / `LANGFUSE_NEXTAUTH_SECRET` / `LANGFUSE_SALT` / `LANGFUSE_ENCRYPTION_KEY`，SDK 默认 base URL 调整为 `http://localhost:3001`。
- **HITL 标注接入生产**：`eval/runner.py` 对低分 L2 样本（维度均值 < `EVAL_HITL_ENQUEUE_THRESHOLD`，默认 0.6）自动推入 Langfuse annotation queue `agentportcore-human-review`（绑定 `human_overall` 分数字段），UI 可见可评审，入队上限 `EVAL_HITL_ENQUEUE_MAX`（默认 50）；`langfuse_client` 新增 `ensure_annotation_queue` / `enqueue_annotation` / `list_annotation_items` / `fetch_completed_annotations` 等原生 API 封装，全部 best-effort。
- **漂移检测接入生产**：`run_drift_check` 对每个 LLM-judge 维度拉取近 24h vs 前 24h 分数，以 prior 的 (mean, std) 为 baseline，z-score 判定漂移（`|z| ≥ 2.0`、双边样本 ≥ 5，`baseline_std=0` 退化绝对偏移），随评测报告打印；纯算法位于 `agentportcore.evaluation.drift`，零外部依赖、离线可测。
- **测试**：新增 `tests/unit/test_evaluation_drift.py` 覆盖漂移算法与生产接入降级；评测体系单元测试 194 项全绿，全量 `tests/unit` 801 passed / 76 skipped / 0 failed（排除 2 个预存环境配置问题文件）。
- **Postgres 合并入主库（以项目 PG 优先）**：Langfuse 不再独立部署 Postgres（原 `:5433` 容器与 `langfuse_pgdata` 卷下线），数据迁移至主库实例（5432）的独立 `langfuse` database，与主业务 `agentportcore` database 物理隔离、零表名/schema 冲突；主库 `template1` 已预装 postgis/pg_stat_statements/vector 等扩展，新建 `langfuse` 库继承等价运行环境。`langfuse` database 与 role 由 `scripts/init-postgres.sql` 幂等创建（删卷干净重建时自动生成），Web/Worker 的 `DATABASE_URL` 指向 `postgres:5432/langfuse`；已验证 admin123 账号数据完整迁移、登录正常。

### 🔧 重构：主运行路径接入 Workflow-Led 主骨架（消除文档与实现偏差）

- **主路径调度外壳替换**：`run_executor.py::_execute_dag_plan` 原约 600 行内联顺序编排（trigger→plan→security_gate→approval→execute→closure 全部硬编码在函数体内）整体删除，替换为委托主路径专属骨架调度器 `MainSkeletonRunner`（`application/use_cases/main_skeleton_runner.py`）：加载 `MainWorkflowBuilder` 构建的固定 `FlowDefinition` 骨架，按其 `node_order` 驱动节点，handler 绑定固定 node_id。
- **运行时行为零漂移**：各节点 handler 逐行搬迁原内联逻辑并复用已验证实现——`security_gate` / `approval` / `closure` 复用 `workflow_nodes.py` 现成节点处理器；`plan`（澄清 / 模型路由 / 四级阶梯规划）、`execute`（SLA 启动 / Federation 路由 / Swarm 兜底 / DAG 执行 / 质量门控）复用 `run_executor` 原逻辑；`execute_run(run_id)` 签名、事件总线事件、终态行为及模块级辅助函数（`_build_dag_run_result` / `_record_dag_outcome_post_hooks` / `_produce_degraded_output` 等）保持不变。
- **不复用自定义 Flow 调度器**：主路径未复用 `FlowRunUseCase`（后者自带四层门禁、记忆固化、`flow_*` 终态事件，与主路径外层职责重复），新建主路径专属 `MainSkeletonRunner` 仅承担骨架调度外壳，避免新旧两套并存。
- **死代码激活**：`deps.py::get_main_workflow()` 工厂此前全仓无调用方，现由主骨架调度器使用。
- **测试**：全量 `engine/tests/unit` 912 passed / 0 failed；同步更新 `test_phase11_17_llm_e2e.py` 中耦合实现文件位置的静态源码扫描断言，扫描范围覆盖新的主路径文件（断言意图不变）。
- **文档**：`docs/ARCHITECTURE.md` / `docs/ARCHITECTURE_QUICKSTART.md` 修正“主骨架由 flow_run 驱动”的过时描述，区分主路径（`MainSkeletonRunner`）与自定义 Flow 端点（`FlowRunUseCase`）两条调度路径。

### 🗑️ 下线：死契约 / 僵尸根包 / 桩执行内核清理（唯一编排架构收口）

- **死契约删除**：移除 `contracts/.../orchestration.py` 中无实现、无调用的 `OrchestrationPort` 协议及其 `__init__` 导出。
- **僵尸根包删除**：整体删除根目录 `orchestrator/` 断链包（`__init__.py` / `builder.py` / `entities.py` / `federation_router.py` / `replanner.py`，导入即 `ModuleNotFoundError`、全仓库无调用方），同步从 `pyproject.toml` pyright include 与 `README.md` 目录树中移除引用。
- **桩执行内核删除（PlanningPort 收口）**：从 `contracts` 与 `engine` 两处 `PlanningPort` 协议移除 `build_graph` / `execute_plan` 方法；删除 `port_group_impl.py` 中 6 个桩函数（`build_graph` / `execute_plan` / `_build_wave_parallel_state_graph` / `_to_langgraph_initial_state` / `_merge_dict_reducer` / `_merge_list_reducer`）及关联 `_builder` / `_compiled_graphs` 字段与孤立导入；`MockPlanningPort` 同步清理。规划与执行主路径唯一收口到双态编排 `build_plan_tiered` + `execute_dag_with_replan`，`PlanningPort` 仅保留计划生命周期细粒度管理能力（节点 CRUD / 状态 / replan / 重算 waves），不影响现有 HTTP 计划管理 API。
- **配套更新**：修正 `replanner.py` S4 策略过时注释；`docs/ARCHITECTURE_QUICKSTART.md` 示例与速查表同步；`tests/contracts/test_core_port_protocol.py`、`tests/integration/test_core_portcore_e2e.py` 适配，删除断言桩特有行为的 `TestLangGraphWaveParallel` 类，测试覆盖度不下降（56 passed）。

### 🗑️ 下线：unified_orchestrator 旧编排路径与 supervisor loop 实验端点

- **后端**：删除 9 个旧源文件（`unified_orchestrator.py` / `state.py` / `canary.py` / `collaboration_node.py` / `plan_review_node.py` / `loop_engineering.py` / `extension_registry.py` / `extensions.py` / `extension_point.py`）；下线 5 个旧端点（`/orchestrator/run`、`/orchestrator/run/stream` 及 `/supervisor/loop*` 系列），`orchestrator` router 仅保留 `/orchestrator/assess`；删除 8 个旧配置字段（`unified_orchestrator_mode` / `unified_orchestrator_canary_percent` / `unified_orchestrator_complexity_llm_enabled` / `deep_agent_max_depth` / `orchestrator_reflect_score_threshold` / `enhanced_orchestrator_mode` / `enhanced_orchestrator_canary_percent` / `enhanced_orchestrator_error_rollback_threshold`）。
- **前端**：移除 `SupervisorPanel` 视图与 `/admin/supervisor` 路由、`SupervisorStream` 组件、`useSupervisorSSE` composable 及旧 SSE 类型（`SupervisorLoopRequest` / `SupervisorLoopResponse` / `SupervisorStreamEvent` / `SupervisorEventCallback`）；`engine-ui-kit` 与 `admin-console` 类型检查零错误。
- **边界**：`orchestrator/` 目录仅保留被主路径复用的子模块（`complexity_evaluator` / `security_gate` / `clarify` / `conflict_negotiation` / `time_travel`）；主执行路径 `run_executor/execute_run` 零回归，全量单元测试 901 passed（仅 2 个预存环境配置失败，与本次无关）。

### 🐛 修复：Checkpoint 回放接口 404 + 列表展示规范

- **Checkpoint 回放 404 修复**:
  - 补建 Alembic 迁移 `v39_checkpoint_deltas_table.py`，创建 Phase17 `PostgresDeltaCheckpointStore` 依赖但缺失的 `agentportcore.checkpoint_deltas` 表（含联合主键索引），已执行 `alembic upgrade head` 生效。
  - `GET /v1/supervisor/checkpoints/{run_id}` 在无快照时返回 `200` + `available=false`（原为 404）；`CheckpointDeltaResponse` schema 新增 `available` 字段，前端 `supervisor.ts` 类型同步。
  - 前端 `CheckpointReplayPanel` 过滤 `available===false` 条目并移除误用的 mock 数据；`FederationCircuitDashboard` 修复单对象响应当数组遍历的静默异常，统一包装数组并过滤空态。
- **列表展示规范**:
  - Run 监控：移除硬编码 mock，改为真实分页拉取 `/v1/runs`（新增 `thread_id` 过滤参数、返回 `total`、对齐 `RunSummary` 字段补 `id`/`attempt_count`，后端按 `created_at DESC`）；前端接入 `el-pagination`，默认按时间降序展示全部记录并分页；表格新增 `Thread ID` 列，点击单元格可一键填入查询框并按该线程精准过滤。
  - Plan 监控：已具备分页且后端 `plan_repository` 按 `updated_at DESC`，符合规范，无需改动。
  - 知识库 / 多模态资源列表：前端按 `created_at` 降序兜底排序，保证按时间降序展示全部记录。
  - Agents 注册表（静态、无时间维度）与 Agent 实例目录（有界、无 `created_at`）按业务特性展示全部记录，不强行分页。

### ✨ 控制台写操作能力补全（admin-console）

- **Plans 计划详情**: 补齐步骤管理操作 — 新增步骤 / 编辑步骤 / 删除步骤 / 上移下移重排 / 在指定步骤后插入；并支持计划状态变更（pending / executing / paused / completed / failed / interrupted）。后端 `portApi.insertPlanStep / replacePlanStep / deletePlanStep / reorderPlanSteps / setPlanState` 接口已就绪，此前视图仅只读展示。
- **Runs 运行列表**: 新增「恢复」操作按钮，调用 `POST /v1/runs/{id}/resume`，仅对 `failed` / `interrupted` 状态可用（从最近 checkpoint 重新入队执行）。
- **TieredBlackboardPanel 三层黑板**: 新增「合并到持久记忆」按钮，调用 `POST /v1/blackboard/{run_id}/merge-memory` 将黑板数据合并写入持久记忆。
- **shared-lib** `engineApi` 补充 `resumeRun` / `mergeBlackboardMemory` 封装，前端类型检查零错误。

### ✨ 新增 (Phase 7: UnifiedOrchestrator 统一编排 + OTel 全链路 — 2026-11-04)

- **UnifiedOrchestrator 统一编排架构**（`engine/orchestrator/unified_orchestrator.py`）:
  - 单一 `build_unified_orchestrator()` 入口，内置 8 个 LangGraph StateGraph 节点
  - **复杂度判定统一委托**: ComplexityEvaluator.evaluate 输出 ComplexityAssessment（level/subtask_count/needs_parallel/needs_reflection/needs_deep_search/target_agents/reasoning）
  - **4 条复杂度路由**: L1 direct_run / L2 simple_plan / L3 full_plan / L4 deep_dispatch（deep_dispatch_node 通过构建子 UnifiedOrchestrator 实例实现 L4 深度嵌套）
  - **LangGraph 原生并行调度**: Command(goto=list[Send]) + Annotated[dict, _merge_dict] / Annotated[list, _list_extend] reducer 处理多节点并发状态更新
  - **AsyncPostgresSaver 自动初始化**: 从 settings.database_url 读取，使用 psycopg AsyncConnection.connect 直构造（修复 from_conn_string 异步生成器 context manager 无法直接实例化的问题）
  - **向后兼容别名**: 保留 `build_plan_and_execute_graph` / `run_plan_and_execute` 别名，保证 core.py canary 逻辑无感知迁移
- **OTel 全链路 Span 深度集成**:
  - `_tracer_span` contextmanager 辅助函数：自动处理 span 开始/结束、异常标记 error 属性、成功标记状态
  - 所有核心节点均通过 `with _tracer_span(...)` 包裹（complexity_eval_node / direct_run_node / planner_node / planner_simple_node / _execute_single_task / evaluate_node / reflect_node / deep_dispatch_node / execute_waves_node）
  - 自动注入 `thread_id` / `orchestration_mode` / `complexity_level` 等 Span 属性
- **SSE 事件流 TYPE_MAP 映射修复**（`server/routers/orchestrator.py`）:
  - LangGraph 内部节点名 → 前端 Literal enum 事件类型映射表
  - complexity_eval→complexity / planner→planner / planner_simple→planner / execute_waves→task_start / _execute_single_task→task_done / direct_run→task_done / evaluate→evaluate / reflect→reflect / deep_dispatch→deep
  - 端点初始状态补全所有 OrchestratorState 必需字段
  - `req.max_iterations` 改为 `getattr(req, "max_iterations", 5)` 兼容旧版请求模型
  - FastAPI 路由添加 `await build_unified_orchestrator()` 异步调用
- **ComplexityEvaluator 统一复杂度判定委托**（`engine/orchestrator/complexity_evaluator.py`）:
  - 输出 ComplexityAssessment 结构体，包含 level/subtask_count/needs_parallel/needs_reflection/needs_deep_search/target_agents/reasoning 全部字段
  - 支持启发式快速判定 + LLM 置信度补偿双轨
- **execute_waves_node 返回类型修复**: 从直接返回 `list[Send]` 改为 `Command(goto=sends)`，适配新版 LangGraph API 要求
- **StateGraph reducer 并行合并修复**:
  - task_results 字段添加 `Annotated[dict, _merge_dict]` reducer
  - nested_results 字段添加 `Annotated[list, _list_extend]` reducer
  - 解决多节点并发写入 InvalidUpdateError（"Can receive only one value per step"）
- **E2E 集成测试覆盖全部 4 条复杂度路径**（L1 / L2 / L3 / L4）
- **213 单元测试零回归**

### 🐛 Bug Fix (Phase 7)

- **Orchestrator SSE event 类型 Literal validation 失败**: LangGraph 内部节点名（如 `complexity_eval`）直接作为 SSE event type 发送 → 前端 Pydantic Literal enum 校验失败 → 引入 `_TYPE_MAP` 映射层
- **AsyncPostgresSaver 导入路径错误**: `langgraph.checkpoint.postgres` → `langgraph.checkpoint.postgres.aio`
- **AsyncPostgresSaver 构造方式错误**: `from_conn_string` 返回异步生成器 context manager → 改为通过 psycopg AsyncConnection.connect 直接构造实例
- **execute_waves_node InvalidUpdateError**: `Expected dict, got [Send(...)]` → 改为 `Command(goto=sends)`
- **execute_waves_node 多节点并发 InvalidUpdateError**: 添加 Annotated reducer
- **OrchestratorRunRequest 缺少 max_iterations 属性**: 使用 getattr 安全访问

### ✨ 新增 (Phase 4/5/6: Dynamic Orchestration Stack)

- **复杂度判定双轨分层判定器** ():
  - LLM 置信度 ≥0.85 且与启发式分歧 ≥1 level 差时直接返回 llm 源
  - 新增 `agentportcore_complexity_fallback` metrics 埋点
- **三层 Agent 选择流水线**:
  - Layer A: Capability 粗筛 (router.py)
  - Layer B: Instance 规则过滤 (instance_selector.py, 接入 capability_graph 24h success_rate + runtime_load)
  - Layer C: LLM 逐节点分配 (dag_plan_builder_v2.py)
- **Replanner S1-S4 四策略框架** (, ):
  - 主路径优先 Replanner，原有 llm_replan 保留作 fallback
  - `execute_switch_agent` 修复：切换 Agent 时从 dag_session.instance_candidates 查找新默认实例
  - 新增 `_try_replanner_v2` / `_try_llm_replan_fallback` / `_publish_replan_event` 辅助函数
  - 埋点 `agentportcore_replan_strategy_selected` metrics
- **运行时 Agent 能力图谱** ():
  - 新增 `register_heartbeat` / `unregister` / `update_runtime_load` / `sweep_offline` / `list_instances`
  - 埋点 `agentportcore_runtime_registry_heartbeat` metrics
- **PlanMemory 双后端架构** ():
  - pgvector 优先 + 内存自动降级
  - 新增 `_hash_embedding` 确定性向量 (384 维, 与 pgvector 表结构对齐)
  - 埋点 `hit_pg` / `miss_pg_threshold` metrics
- **pgvector 持久化层**:
  - `PlanMemoryEntryORM` 模型 (postgres/models.py)
  - `PlanMemoryRepository` 仓库，原生 SQL `<=>` cosine 操作符 (plan_memory_repository.py)
  - Alembic migration: `w1x2y3z4a5b6_add_plan_memory_entries.py`
- **DagPlan 历史检索入口** ():
  - PlanMemory 检索 + 拓扑结构 refinement
  - 埋点 `agentportcore_dag_node_assignment_latency_ms` metrics
- **运行时 DagSession 扩展** ():
  - 新增 instance_candidates / user_query / last_error 三个字段供 Replanner 透传
- **后端状态 API**:
  - `GET /v1/dynamic/plan-memory/stats`
  - `GET /v1/dynamic/capability-graph/dump`
- **智能路由强制化 + 手动 Agent 选择移除**:
  - 后端 `core.py` 删除 `slug_override` 分支，所有请求强制走 meta_router 三层流水线
  - `CreateRunRequest.agent_slug` 从必填改为可选，仅作为偏好排序提示
  - `via` 标签新增: `auto_route_pref` / `fallback_agent` / `fallback_chatbot`
  - 前端 `App.vue` 移除 agent 下拉框，替换为 "🧭 智能路由·自动选择最佳 Agent" 提示标签
- **CapabilityGraph ↔ PlanMemory 双向联动**:
  - `CapabilityGraph.success_rate_of(slug)` 查询 24h 成功率
  - `PlanMemory.store()` 时把 primary_agent/sub_agents 执行结果喂给 `CapabilityGraph.record_execution`
  - `PlanMemory.find_similar()` 排序乘 `cg_weight = 0.6 + 0.4 * success_rate` 加权
  - PlanMemoryEntry 新增 `feedback_score` / `feedback_count` 字段
- **PlanMemory Feedback 闭环**:
  - 后端 `POST /v1/plan-memory/feedback` 路由（`advanced.py`）
  - `PlanMemory.apply_feedback(plan_id, score, comment)` 指数加权更新 feedback_score
  - 前端 `Runs.vue` 👍Feedback 按钮 + 评分滑块对话框（0-1 步进 0.1 + 可选备注）
  - shared-lib portApi 新增 `applyPlanFeedback`
- **Replanner S4 Layer B 深度接入**:
  - LLM prompt `agents_raw` 融合 `instance_candidates.keys()` + `available_agents` 全量
  - SSE 事件 `dag_replan_triggered` payload 穿透 `strategy` 字段（S1-S4）
- **Phase 开关渐进式配置**:
  - 7 个开关默认值: Phase2 Layer B InstanceSelector=True, 其余全 False
  - `GET /v1/dynamic/switches` 聚合返回所有 phase 开关状态
- **SSE EventSource 原生 API 解析器** (`sse.ts`):
  - 自动解析后端 SSE 推送的 JSON `{event_type, payload, seq}` 结构
  - 支持 `resumeFromSeq` 断点续连
- **pytest 单元测试骨架**:
  - `test_capability_graph.py` (8 tests, 覆盖 heartbeat/record/sweep/rank/list)
  - `test_plan_memory.py` (7 tests, 覆盖 store/find/cosine/embedding)
  - pyproject.toml pytest 配置: testpaths/asyncio_mode/pythonpath

### 🐛 Bug Fix

- `run_executor.py::_execute_dag_plan`: `return final_output` 移到 post-hooks 之后，修复 `_record_dag_outcome_post_hooks` 永远不可达
- `instance_selector.py`: 打分公式接入 capability_graph 的 24h success_rate，替换原硬编码 success_rate_7d=0.0
- `replanner.py::execute_switch_agent`: 切换 Agent 时不再沿用旧的 config_instance_id
- **前端 admin-console**:
  - 新增 `DynamicOrchestration.vue` 动态编排状态面板 (PlanMemory stats + CapabilityGraph 实例表)
  - 新增 `/admin/dynamic` 路由
  - shared-lib portApi 新增 `getPlanMemoryStats` / `getCapabilityGraphDump`

### 🐛 Bug Fix & 架构加固 (本轮)

- **23 个 F821 Undefined name 真实 bug 修复**:
  - `graph.py :334`: 删除 git merge 污染的 RiskLevel/governance 垃圾代码块
  - `dag_exec.py`: `asyncio` 未导入、`_check_cancelled` → `check_cancelled` (正确函数名)
  - `runtime.py`: `inspect` 未导入
  - `retrieval/engine.py`: `select` (sqlalchemy) 未导入
  - `main.py`: `Literal` 未导入
  - `multimodal.py`: `Any` 未导入 (ruff --fix 把 fastapi 导入搞坏 → 手动精确修复)
  - `session.py`: `Any` 未导入
  - `flows.py`: `FlowDefinition` lazy import 补全、`:620` dead code 删除 (return JSONResponse 后孤立的 return make_sse_response)
- **ruff isort 错误自动修复**: 210 处 I 规则 import 排序自动整理; 配置 `extend-exclude = ["scripts/archive", "frontend", "deploy"]` 排除归档目录

### 🛡️ 生产安全加固

- **prod-init-db.py --execute CONFIRM 二次确认**: 默认强制输入 `CONFIRM` 才真的 DROP，`--yes/-y` 绕过 (CI 用)
- **check_migrations.py LIVE fcntl 并发锁**: `LOCK_EX | LOCK_NB` 实现同一时刻只允许一个 LIVE check，防多个进程同时 DROP+CREATE DB
- **/health 端点加 db_version**: HealthResponse schema 新增 `db_version: str | None` 字段，运行时探测 `agentportcore.alembic_version` 暴露当前 migration revision
- **script.py.mako 改进模板**: 新增 AgentPortCore 特有的 psycopg.sql.Identifier schema 安全拼接注释、对称 downgrade 骨架、幂等 guard 提示、零业务导入原则

### 🧰 DevEx 工具增强

- **Makefile 加 migration-new target**: `make migration-new MSG="描述"` 一键创建 revision


### 🔬 测试覆盖 + 兼容性修复

- **import_from_agentorch.py 首次 pytest 覆盖** (`tests/scripts/test_import_from_agentorch.py`):
  - TestHashApiKey: 确定性 / 不同 key 不同 hash / 64 位 hex
  - TestDetectSchema: SQLite 返回 main schema
  - TestFetchTables: 发现 SQLite 无 pg_tables → 新增 `sqlite_master` 回退
  - TestCountTable: 计数正确性
  - 6/6 通过
- **import_from_agentorch.py dialect-aware 重构**:
  - 新增 `_fqtn(schema, table, dialect_name)` helper → Postgres `"schema"."table"` / SQLite `"table"`
  - `_fetch_tables` 双路径: Postgres `pg_tables` / SQLite `sqlite_master`
  - `_count_table` SELECT COUNT FROM dialect-aware
  - 主流程 SELECT * 和 INSERT INTO 全部用 `_fqtn` 拼接
  - INSERT 冲突处理: Postgres `ON CONFLICT DO NOTHING` / SQLite `INSERT OR IGNORE`

### 🐛 F811 Redefinition 真实 bug 修复 (ruff 扫描发现)

- **content_block.py L12/L15**: Pydantic 字段 `text: str | None` 与 classmethod `text()` 同名 → classmethod 改名为 `from_text()`
- **dense_retriever.py L56/L147**: `multi_backend_dense_retrieve` 函数完整定义了两次（后者覆盖前者）→ 删除第一个残留副本
- **registry.py L26/L48**: `KnowledgeSourceRegistry.get()` classmethod 与实例方法 `get(kind)` 同名冲突 → classmethod 改名为 `instance()`, 同步所有 5 处调用点
- **flows.py L4**: 删除 dead code 遗留的 `make_sse_response` unused import

### 🧹 清理

- **scripts/archive/** 整个目录删除: 包含语法损坏的 `gen_missing_tables_migration.py` (已完成使命)
- **ruff per-file-ignores**: `routers/*.py` 加 `["E402", "I"]` 禁用 isort 自动拆分 FastAPI import (防止上次 fastapi import 被误拆的 bug 重演)
- **ruff extend-exclude**: pyproject.toml 排除 `scripts/archive`, `frontend`, `deploy`


### 🐛 import_from_agentorch.py 4 个真实 bug 修复 (端到端测试发现)

- **`migrate()` 硬编码 `return 0` → `return total_imported`**: 实际迁移成功但永远返回 0，脚本无法通过 exit code 传递迁移结果
- **无目标表存在性检查 → `_table_exists()` + guard**: `_count_table` 直接查不存在的表 → 崩溃; 主流程先 check 再 migrate
- **dialect 不兼容 → `_fqtn()` + SQLite 双路径**: PostgreSQL `"schema"."table"` / SQLite `"table"`; `_fetch_tables` 查 pg_tables / sqlite_master; INSERT 冲突 ON CONFLICT DO NOTHING / INSERT OR IGNORE
- **自动注入 tenant_id 但不保证目标表有该列**: 脚本假设目标 schema 已 RLS-prepared; 新 guard 先检查目标表存在，不存在则 skip 并告警

### 🧪 首次端到端 SQLite 集成测试 (8 tests)

- `test_full_migration_dry_run`: 验证 dry-run 返回正确计数 + 不写数据
- `test_full_migration_apply`: 验证 apply 真正写数据 + tenant_id 注入到新行
- 6 个单元测试 (hash_api_key / detect_schema / fetch_tables / count_table)
- 全绿

### 🖥️ Frontend type-check 修复

- `fake_ports.ts` 加 `// @ts-nocheck`: mock 文件不参与生产类型检查; vue 依赖不在 shared-lib package
- `shared-lib/package.json` 加 `@types/node` devDependency: `process.env` / `require` 合法类型

### 🔧 其他修复

- **check_migrations.py LIVE Windows 兼容**: fcntl (POSIX) → try/except ImportError fallback msvcrt (Windows) → file PID 标记 (纯 Python)
- **main.py /health Prometheus gauge**: `db_migration_heads_match{revision}` + `db_migration_current_revision`; Grafana alert 规则已写 deployment.md
- **ruff F401 批量修**: 24 条 F401 → 14 条 (非 __init__ 的真实死代码)
- **ruff routers isort 禁用**: per-file-ignores 加 `routers/*.py = ["E402", "I"]` 防 fastapi import 被误拆

### 🚀 import_from_agentorch.py 功能增强 (列映射 + DSN 安全输入)

- **`COLUMN_MAPPINGS` 字典**: 表内列重命名支持 — `conversations.conversation_id → sessions.session_id` 自动转换; 可扩展
- **`TABLE_PAIRS` 驱动**: 替代硬编码 plan list, 新增表对只需加一行
- **`_resolve_dsn()` 三源解析**: CLI `--source URL` / `--source-dsn-env VAR` / `--source-dsn-file PATH` 三选一; 密码不走 ps
- **`_table_exists()` guard**: 目标表缺失时 skip + warn, 不再 SELECT 崩溃
- 测试覆盖 **14/14**: hash_api_key ×3, detect_schema ×1, fetch_tables ×1, count_table ×1, 端到端 dry-run/apply ×2, 列映射 ×1, DSN 解析 ×5

### 📈 db_heads_match Prometheus gauge 正确 API 修复

- 上一轮写错 adapter 方法名; 改用 `metrics.set_gauge(name, float)` — MetricsCollector 已有原生 API
- `/health` 端点每次刷新缓存时注入 `db_migration_heads_match` + `db_migration_current_revision`
- 直接进 MetricsCollector `_gauges`, Prometheus adapter 的 `render_prometheus()` 自动导出

### 🧹 ruff 279 errors → 6 errors

- `ruff --fix`: 285 条可自动修 (import 排序/拆分/缺失/多余空格等)
- `ruff --unsafe-fixes`: 额外 9 条 (with 合并/context manager)
- 剩 6 条: 4 条 SIM115/SIM117 嵌套 with, 1 条 B025 duplicate Exception, 1 条风格建议
- F401 全部清零: optional-dep import (numpy/pandas/openpyxl/CollaborationPort 等) 用 `# noqa: F401` 标注; __init__.py re-export 加 `__all__`

### 💻 check_migrations.py Windows 兼容完善

- fcntl → ImportError fallback msvcrt → pure-Python PID 标记
- stale lock mtime > 1800 注释 "30 min 进程崩溃残留自动清理"

### 验证矩阵

| 项目 | 结果 |
|------|------|
| Postgres pytest | **844 passed, 63 skipped** |
| SQLite pytest | **844 passed, 63 skipped** |
| import 脚本 | **14/14 passed** |
| ruff | **6 errors (风格)** |
| frontend type-check | **0 error** |
| OpenAPI | **db_version + db_heads_match** |

### 🔧 本轮收尾（2026-10-30）

#### 后端 Bug Fixes

- **SSE 帧格式修复** (`routers/_shared.py:_sse_frame`):
  - 旧版发送非标准 `seq:` 字段 + `event:` 字段，导致 EventSource `onmessage` 不触发
  - 新版改为：标准 `id: {seq}`（EventSource 自动填充 `lastEventId`）+ data 内 JSON 包装 `{"event_type","payload","seq"}`
  - 前端 EventSource 直接通过 `onmessage` + `JSON.parse(data)` 解析，无需自定义 `addEventListener`
- **pgvector 迁移字段类型修复** (`w1x2y3z4a5b6_add_plan_memory_entries.py`):
  - `query_embedding` 从 `sa.Text()` 改为 `pgvector.sqlalchemy.Vector(384)`，与 IVFFlat + vector_cosine_ops 索引匹配
- **三层流水线集成测试修复** (`test_three_layer_pipeline.py`):
  - `rank_candidates` 参数从 `required_caps=` 改为位置参数 `slugs=`
  - `BuildPlanInput` 导入路径修正
  - 快照 key 构造与实际实现对齐

#### 后端新增

- **`POST /v1/dynamic/switches`**: 返回 Phase1–Phase5 全部 8 个增量开关状态
- **dag_exec SSE 集成测试** (`test_dag_exec_sse_e2e.py`): 4 用例覆盖 complexity_level / plan_memory_hit 注入 / 节点失败事件
- **PlanMemory pgvector e2e 测试** (`test_plan_memory_pg_e2e.py`): 5 用例，真实 PostgreSQL + pgvector 环境下 store/find_similar 全流程验证 + graceful degrade 验证

#### 前端新增

- **`shared-lib/src/utils/sse.ts`**: EventSource 客户端 + DAG 事件过滤器，后端帧格式对齐 (`id:` + JSON data 包装)
- **DynamicOrchestration.vue 重构**:
  - 4 列 Phase 开关状态网格
  - ⚡ Run Event Stream (SSE) 实时面板（connect/disconnect/Latest Run/DAG-only 过滤/终端风格事件流）
  - PlanMemory + Capability Graph 状态卡片
  - 运行时 Agent 实例表格（success_rate + runtime_load 双 progress bar）

#### 基础设施

- Alembic 22 次迁移空库 `upgrade head` 验证通过，45 张表创建，HEAD = `w1x2y3z4a5b6`
- openapi.json 重新生成：212 端点（+4 dynamic 新端点）
- 全量测试：74 passed（含 5 pgvector e2e），0 failed
- 前端 TS 编译：shared-lib + admin-console 零错误

## v0.4.1

### 🐛 Bug Fix (本轮 Alembic + Helm + init-postgres)

- **env.py online 模式 engine_from_config 忽略 -x sqlalchemy.url**: 之前 `engine_from_config(config.get_section(...))` 只读 alembic.ini section, database.py subprocess 传的 `-x sqlalchemy.url=host=postgres` 完全被忽略; docker-compose migration-runner 因 host=postgres 而非 localhost 导致连接失败; 新增 `_resolve_sqlalchemy_url()` 三优先级: `-x CLI > AGENTPORTCORE_DB_URL env > ini 硬编码`, online 模式手动注入 section override
- **init-postgres.sql pg_jieba/zhparser CREATE EXTENSION crash**: ParadeDB pg18 和标准 Postgres 18 都不带这两个中文分词扩展, 原脚本直接 `CREATE EXTENSION` 导致 docker-entrypoint-initdb.d 失败 → Postgres 容器启动 crash; 改为 `DO block + pg_available_extensions 探测` 自动跳过不可用扩展, CREATE EXTENSION IF NOT EXISTS 保持幂等
- **Helm _helpers.tpl 模板名 agenthexcore → agentportcore**: 全部 include 引用 (api-deployment.yaml / worker-deployment.yaml / hpa.yaml / ingress.yaml / service-*.yaml / secret-mtls.yaml / controller/*) 都引用 `agentportcore.fullname/env/labels`, 但 _helpers.tpl 定义的是 `agenthexcore.*`, Helm template 渲染直接失败; 全局替换拼写错误
- **Helm 环境变量名 DATABASE_URL → AGENTPORTCORE_DB_URL**: 应用代码 database.py + env.py 统一读 `AGENTPORTCORE_DB_URL`, Helm 注入 `DATABASE_URL` 导致 K8s 部署时 Alembic 连不上; 同步 Helm values.yaml database section, secretRef 场景 username 也改为 `$(DATABASE_USERNAME)` env var 引用
- **database.py parents[6] 魔法数**: `Path(__file__).resolve().parents[6]` 硬依赖目录深度 (database.py 在 engine/src/agentportcore/engine/infrastructure/postgres/ → 6 级上级是 AgentPortCore/ root), 目录结构变动会 silent crash; 改为从文件位置向上遍历, 找第一个包含 alembic.ini 的目录作为项目根
- **prod-init-db.py / check_migrations.py 硬编码 public schema**: init-postgres.sql 创建 agentportcore schema, PostgreSQL 默认 search_path="$user", public, $user 展开为连接用户名 → Alembic/SQLAlchemy 实际在 agentportcore schema 建表; 但两个脚本硬编码 `schemaname = 'public'` 查询, 导致 dry-run 显示空表, verify 找不到 alembic_version; 新增 `_detect_target_schema(dsn)` 从 search_path 动态解析第一个存在的业务 schema, 同时 prod-init-db 的 _execute_wipe / _verify_schema 也改为 schema 参数化; check_migrations 的 critical tables 查询去掉 public 硬编码, alembic_version 双 schema fallback (agentportcore → public)

### 🐛 Bug Fix (本轮 schema 自感知 + 安全加固 + 文档)

- **import_from_agentorch.py 硬编码 public schema + SQL 无 schema 前缀**: 源和目标各加 `_detect_schema(engine)` 从 search_path 动态解析实际业务 schema; `_fetch_tables` / `_count_table` / `SELECT * FROM` / `INSERT INTO` / `DELETE FROM` 全部参数化 schema, 拼接为 `"schema"."table"` 形式
- **prod-init-db.py --dsn 密码泄露**: 新增互斥 DSN 输入方式: `--dsn <url>` (原有的, 风险) / `--dsn-env [VAR_NAME]` (默认 AGENTPORTCORE_DB_URL) / `--dsn-file <path>` (读文件第一行); 默认推荐 --dsn-env / --dsn-file 避免 ps aux 泄露
- **check_migrations.py LIVE 模式 DROP+CREATE DB 无 agentportcore schema**: live_check 重置 DB 时 DROP DATABASE + CREATE DATABASE 不会触发 init-postgres.sql (只在 docker-entrypoint-initdb.d 第一次启动时跑); 补 CREATE SCHEMA agentportcore + GRANT ALL + vector/pg_search extension, 确保 Alembic 建表到正确 schema; 同时 plans/plan_steps smoke test SQL 全部 schema 参数化
- **check_migrations.py plans/plan_steps 硬编码 SQL 无 schema 前缀**: 修复同 prod-init-db.py 的 schema detect, psycopg.sql.SQL + Identifier 安全拼接所有 SQL
- **deployment.md revision ↔ 语义对照表 + 回滚策略**: 第九节 DB Migration 管理扩展为 5 个子节 (基本命令 / 20 步完整对照表 / 链路图 / 回滚策略 / Schema 设计); 回滚策略覆盖生产 PIN 版本降级 + 增量回滚 + 蓝绿回滚三种场景

### 🐛 关键修复 (本轮)

- **agent_config router async bug**: PUT update_config_instance 和 DELETE delete_config_instance 都漏写 await, 导致返回 coroutine 对象而非结果; 已修复并加 AgentConfigVersionConflictError → HTTP 409 映射
- **agent_config router service 层统一**: PUT/DELETE 原直接调用 repo (且漏 await), 现全部走 AgentConfigService; 新增 set_default_instance → PUT /agent-configs/{instance_id}/set-default 端点
- **DatabaseManager.is_available() 统一入口**: 将 PostgresAgentConfigInstanceRepo 和 TenantRepository 各自重复的 socket 探测 + SQLite 快速路径统一为 DatabaseManager 静态方法; agent_config 删除 30 行重复代码, tenant 从 URL 前缀判断升级为真正的 socket 探测
- **conftest env var 覆盖顺序**: 测试环境只设了 DATABASE_URL, 但 settings 还读 AGENTPORTCORE_DB_URL (短横线), .env 里的 postgres URL 抢占导致 sqlite fallback 不生效; 已同时设置三个 key
- **Postgres repo sqlite UUID 绑定**: sqlite3 不支持 UUID 对象直接传 SQL 参数 → 所有 instance_id 入口统一 str() 归一化
- **Postgres repo socket host/port 硬编码**: localhost:5432 替换为从 database_url 动态解析, 支持远程/非默认端口 PG 实例
- **routers/__init__.py agent_config_router 遗漏**: FastAPI 应用初始化时只注册了 planning/collaboration/intervention 三个 router, agent_config 完全漏注册导致所有 /v1/agent-configs/* 端点返回 404; 已补充 import 和 API_ROUTERS 注册
- **AgentConfigService 层 coroutine 对象错误**: create_instance/get_instance/list_visible/resolve_context 四个方法直接 return port 调用结果而非 await, 返回 coroutine 对象而非真正结果; 全部加 await
- **InMemoryAgentConfigInstanceRepo 方法签名不匹配**: 所有 8 个端口方法原本是普通 def 而非 async def, 与 Port 接口定义不一致; 全部改为 async def
- **DatabaseManager 单例化 + 环境变量优先级统一**: 之前每次 import 都新建 SQLAlchemy engine, 导致测试间状态残留; 加 __new__ 单例模式, 统一三个环境变量优先级 (AGENTPORTCORE_DB_URL > AGENTPORTCORE_DATABASE_URL > DATABASE_URL), __init__ 中 hasattr guard 防止重复初始化
- **TestAgentConfigAPI 测试间状态污染**: 每个测试用相同 tenant_id='t1' + user_id='u1', 导致 list_visible_acl/resolve_context 出现数据残留冲突; 每个测试用独立 _uniq_user() 生成唯一 tenant_id + user_id, 完全隔离
- **agent_config API 全链路 E2E 测试**: 新增 8 个端点覆盖: create, update (OK + OCC 409), delete, list_visible ACL 三用户三可见性, resolve_context, set_default, 404; Blackboard import_from_isolated_node 新增 3 个单元测试; 全量测试 762 passed
- **DatabaseManager._resolve_url() 缺 AGENTPORTCORE_DATABASE_URL**: 上一轮声称统一三个环境变量但代码只实现了两个 key; 补全 AGENTPORTCORE_DATABASE_URL, 优先级现完整为: AGENTPORTCORE_DB_URL > AGENTPORTCORE_DATABASE_URL > DATABASE_URL > Settings 默认
- **DatabaseManager.reset() 类方法**: 单例模式在测试切换数据库配置时无法清理; 新增 reset() 先 dispose engine 再置 _instance=None, 同步处理 asyncio 有无 running loop 两种场景
- **SharePolicy.DEPARTMENT 空 department_id bug**: `is_visible_to` 未校验 department_id 非空, 导致调用方 department_id="" 时 DEPARTMENT scope 配置错误地对所有人可见; 修复为 `bool(department_id) and department_id in allowed_department_ids`
- **Port 接口 vs 实现签名审计**: AgentConfigInstancePort / PlanningPort / CollaborationPort / InterventionPort 四个核心 Port 的所有 async/sync 方法签名全量对齐验证, 零 missing / 零 async/sync 不匹配; 历史修复 InMemoryAgentConfigInstanceRepo async def 生效
- **share_scope 4 种枚举独立 ACL 测试**: 新增 5 个 E2E 测试覆盖 tenant (同租户可见 / 跨租户不可见)、department (成员可见 / 非成员不可见 / 空 department_id 一律不可见)、private (owner + 白名单用户可见 / 陌生人不可见)
- **InterventionPort 正向 E2E 测试补全**: 新增 test_trace_with_data_returns_entries / test_rollback_known_plan_returns_success_true, 通过注入 intervention._traces 数据验证正向路径; 现有 rollback 未知 plan / trace 空 session 两个负向测试保留
- **全量测试 769 passed**: 比上一轮新增 7 个测试 (5 share_scope ACL + 2 Intervention 正向), 0 failed / 0 new skipped
- **PIL fallback 测试模块导入拦截失效**: test_image_without_pil_fallback_to_none 用 `del sys.modules['PIL']` 模拟 PIL 缺失, 但 Python 会从 site-packages 重新导入 PIL 导致测试始终失败; 改用 `monkeypatch.setitem(sys.modules, 'PIL', None)` 拦截, 确保 fallback 逻辑被触发
- **DagExecutorV2 blackboard.write() 参数签名不匹配**: 原代码 `self._blackboard.write(key, result, node_id=node.node_id)` 调用方式错误 — ExecutionBlackboard.write() 是关键字参数且需要 `run_id` / `key` / `value` / `writer`; 修复为正确关键字调用 + 正确缩进 (本次 Edit 引入的 IndentationError 已一并修复)
- **Postgres 容器全链路 CRUD + OCC + ACL 验证**: 启动 Docker postgres:18 容器, 真实跑通 PostgresAgentConfigInstanceRepo 的 create / get / update (含 AgentConfigVersionConflictError OCC 冲突) / list_visible (ACL 四层可见性) / delete 全链路, 零差异 InMemory 实现
- **Alembic env.py 模块级导入副作用根除**: 原 env.py import models → postgres/__init__.py eager import tenant_repository → 模块级 `_create_default_instance()` 立即连接 DB, 污染 Alembic NullPool 连接导致 `InFailedSqlTransaction`; 替换为 Alembic 默认模板, 零 agentportcore 导入, target_metadata=None (全部手写 DDL)
- **c7d8e9f0a1b2 CREATE EXTENSION vector transaction 污染**: 容器未装 pgvector → CREATE EXTENSION 失败 → psycopg transaction aborted → try-except 虽捕获但未 ROLLBACK; 修复为 AUTOCOMMIT isolation 连接隔离 extension 创建尝试
- **f1a2b3c4d5e6 pg_search/pg_bm25 同样模式修复**: CREATE EXTENSION loop 同样用 AUTOCOMMIT isolation 包裹, 避免第一个失败后 transaction 污染后续 migration
- **l1m2n3o4p5q6 try/except drop_column → DROP COLUMN IF EXISTS**: 原 `op.drop_column()` 被 try-except 包裹, 失败时 transaction 进入 aborted 状态污染 Alembic 外层事务; 替换为 Postgres 原生 `ALTER TABLE ... DROP COLUMN IF EXISTS`, 幂等安全
- **m2n3o4p5q6r7 / n4o5p6q7r8s9 缺表防护**: 原无任何表存在性检查, 直接 ALTER TABLE messages / knowledge_files 会因表未创建而 crash; 新增 table_exists guard + column_exists guard, 表不存在则 pass
- **q1r2s3t4u5v6 VECTOR 列 pgvector-graceful fallback**: 原硬编码 `Vector(384)` SQLAlchemy 列类型, 容器未装 pgvector 时 migration 直接失败; 新增 `_vector_col()` 运行时检测 pg_extension, 存在时用 Vector, 否则回退 FLOAT ARRAY
- **h4i5j6k7l8m9 information_schema 查询跨数据库兼容**: 原 `SELECT FROM information_schema.tables` PostgreSQL 专属语法 (SELECT FROM 无 target), SQLite 报错; 已确认为独立运行的 migration, SQLite 不执行此 migration 链
- **Alembic 迁移链完整性验证 19/19**: 从空 DB 到 head s1t2u3v4w5x6, 全部 19 个 migration 成功运行, 无 crash / no-op / table_exists / column_exists 误报
- **ensure_initialized Alembic + create_all 双层保障**: 原 Alembic 成功则跳过 create_all(), 导致 models.py 有 36 张表但 Alembic 只建了 13 张, 28 张缺口永远缺失; 改为 Alembic 后始终跑 create_all() (create_all 幂等, 只补缺表)
- **全量测试 830 passed / 63 skipped / 0 failed (Postgres)**: 真实 Docker postgres:18 容器, 完整 Alembic 迁移链 + create_all 初始化, 全量测试 830 passed
- **SQLite ↔ Postgres 双模式一致性**: SQLite in-memory 同样 830 passed / 63 skipped / 0 failed, 零差异
- **create_all Vector 列 pgvector 运行时降级**: Alembic → create_all 双层保障中，create_all 前自动检测 pgvector 扩展，将 Vector(384)/Vector(1024) 原地降级为 FLOAT ARRAY，彻底消除 Postgres 容器未装 pgvector 时的 `type "vector" does not exist` crash；空 DB → ensure_initialized → 41 表（13 Alembic + 28 create_all）全量创建，零 warning
- **根目录 alembic.ini asyncpg → psycopg**: alembic.ini sqlalchemy.url 原硬编码 asyncpg 驱动，但 Alembic 是同步框架必须用 psycopg；否则会触发 `MissingGreenlet: greenlet_spawn has not been called`；已改为 `postgresql+psycopg://`
- **check_migrations.py LIVE DSN 三态区分**: 同时维护 `_sync_dsn`（Alembic `-x sqlalchemy.url=` 覆盖）、`_psycopg_dsn`（psycopg.connect 纯 postgresql:// URL）、原 `dsn` 输入参数；修复了之前 asyncpg URL 传给 psycopg / alembic 的两个独立 bug
- **merge_heads migration docstring 加 no-op**: check_migrations.py 静态扫描只认 "no-op" / "noop" 关键字，merge_heads 原本已说明是 merge，但无关键字 → 触发 warning；已加 "(no-op)" 消除
- **migration-check LIVE 全绿**: STATIC 18 migration files, 0 errors; LIVE reset + alembic upgrade head + 6 critical tables 验证 + smoke INSERT + alembic downgrade base → 全部通过
- **最终验证**: Postgres 空 DB → Alembic upgrade head (19/19) → Vector 降级 → create_all → 41 表, 830 passed / 63 skipped / 0 failed; SQLite 双模式同样 830/830, 零差异
- **scripts/prod-init-db.py 生产 DB 初始化 / 蓝绿切换**: 一键 DROP 全部 TABLE + ENUM + alembic_version → alembic upgrade head → Done ✅; 默认 dry-run, --execute 真执行, --target pin 指定版本; 独立 psycopg 同步连接 + subprocess 调 alembic CLI, 零 agentportcore 导入, 无模块级副作用
- **Makefile migration-downgrade-all 修复**: 原引用 `Database.reset_all_migrations()` —— 该类/方法不存在 (Database 类从未定义, DatabaseManager 只有 reset); 替换为 `alembic downgrade base`, 已验证: downgrade base 清空所有 Alembic 表 (13 张), upgrade head 19 步完整回滚到 s1t2u3v4w5x6
- **Helm NOTES.txt pgvector + 蓝绿 DB 提示**: 新增 #9 (Postgres 扩展部署指南: ParadeDB 推荐 / 标准 Postgres 降级说明 / initdb job SQL 示例) + #10 (prod-init-db.py 蓝绿切换用法: dry-run → execute → --target pin)
- **t1u2v3w4x5y6 补齐全部 28 张缺表 Alembic migration**: 原 models.py 有 41 张表但 Alembic 只建了 13 张，28 张（messages, users, projects, conversations, agent_runs, knowledge_chunks 等核心业务表）依赖 create_all fallback；新增 migration 从 Base.metadata 自动生成完整 DDL，knowledge_chunks.embedding 列已降级为 FLOAT ARRAY（与 pgvector graceful 策略一致）
- **migration 链从 19 → 20，最终 head = t1u2v3w4x5y6**: 空 DB → alembic upgrade head → 41 表全部由 Alembic 创建，create_all 不再作为必须的 fallback，仅在 Alembic 失败时兜底
- **migration-check LIVE 全绿**: DROP DATABASE + CREATE DATABASE 重建 → alembic upgrade head t1u2v3w4x5y6 → 41 表存在 → 6 critical tables 验证 → smoke INSERT → alembic downgrade base 全部通过
- **全量验证**: Postgres 空 DB → Alembic 20/20 → 41 表, 830 passed / 63 skipped / 0 failed; SQLite 同样 830/830 双模式一致
- **Alembic 调用方式重构: subprocess 零 event-loop 耦合**: 原来 `alembic.command.upgrade()` 直接在 `run_in_executor` 里跑, 与 async engine 的连接池和 NullPool 存在潜在竞争; 现在改用 `subprocess.run([python -m alembic -c alembic.ini -x sqlalchemy.url=... upgrade head], cwd=project_root)`, Alembic 在独立进程中运行, 完全脱离主进程 event loop、共享连接、模块级副作用, 彻底消除极端 event loop 切换风险
- **ensure_initialized() Vector 降级简化**: 原来 `_patch_vector_columns_for_create_all()` 在运行时原地 mutate `Base.metadata.columns[i].type = FLOAT ARRAY` (副作用脏); 现在 Alembic migration t1u2v3w4x5y6 已把 embedding 列硬编码为 FLOAT ARRAY, create_all 无需再 patch, 仅保留 `_check_pgvector_graceful()` 在 pgvector 缺失时打 warning 日志
- **prod-init-db.py --verify**: 升级后自动验证 41 张表完整性 + alembic_version + pgvector 扩展状态, 蓝绿切换的最后一道安全网
- **Helm values.yaml database.image**: 新增 `database.image.{repository, tag}` (默认 postgres:18), ParadeDB pg18 改为注释示例, 用户可一键切换
- **ARCHITECTURE.md 数据层同步**: 19→20 migrations、41 表全覆盖、t1u2v3w4x5y6 HEAD、create_all 降级为 graceful fallback
- **scripts/gen_missing_tables_migration.py 归档**: 一次性生成器移到 scripts/archive/, t1u2v3w4x5y6 已提交后不再需要
- **env.py _resolve_target_metadata() → 恒返回 None, 彻底屏蔽 models 模块副作用**: 之前尝试在 env.py 里 import Base.metadata 触发 database.models → tenant_repository 模块级 _create_default_instance() → 连接失败 crash Alembic; 手写 DDL migration 根本不需要 autogenerate, 恒返回 None 即可
- **Alembic subprocess 路径 parents[6] 修复**: `Path(__file__).resolve().parent.parent.parent.parent.parent.parent` 等于 `engine/` 目录, alembic.ini 在 `AgentPortCore/` 需要 parents[6]; 之前错误导致 `No script_location` crash
- **根目录 alembic.ini sqlalchemy.url 恢复**: 之前误改成模板值, 但 env.py 用 engine_from_config 读 section 而非 main_option, 不受 -x override 影响, 必须硬编码真实 URL; migrations/alembic.ini 保持独立 (CWD 在 migrations/ 目录时 Alembic 自动用它)
- **merge_heads 文件重命名 p1q2r3s4t5u6 → merge_heads_001**: revision id 是 merge_heads_001, 之前文件名前缀不一致, 已改为 merge_heads_001_merge.py 消除歧义
- **init-postgres.sql 已含 pgvector/pg_search/pg_trgm/pg_jieba/zhparser**: docker-compose postgres 用 ParadeDB pg18, 挂载 init-postgres.sql, CREATE EXTENSION IF NOT EXISTS 幂等安全
- **prod-init-db --verify 验证**: 41 表完整性 + alembic_version(t1u2v3w4x5y6) + pgvector 状态, 蓝绿切换安全网
- **SQLite ↔ Postgres 双模式回归一致性**: 切换 AGENTPORTCORE_DB_URL 环境变量后全量测试均为 781 passed / 54 skipped / 0 failed, 零差异
 — 2026-10-27

> **融合方案第二批落地 (18 项完整清单)**
> 其中 🔴 = 待深化, 🟢 = 已完成.
>
> | # | 类别 | 条目 | 状态 |
> |---|------|------|------|
> | 1 | Domain Port | SchedulerPort.submit_run 追加 queue_policy / thread_id / priority — 融合 QueuePort 三种排队策略 | 🟢 |
> | 2 | Domain Port | ACLPort 追加 check_instance_access() / filter_instances() — 与 SharePolicy 协作 | 🟢 |
> | 3 | Domain Service | ConditionalExpressionEvaluator AST 白名单安全求值器 | 🟢 |
> | 4 | Domain Service | DagExecutorV2 五种 ExecutionMode 统一路由 | 🟢 |
> | 5 | Domain Service | HandOffSerializer HANDOFF 上下文序列化 | 🟢 |
> | 6 | Domain Service | ExecutionModeValidator 3 组互斥对 + validate_handoff() | 🟢 |
> | 7 | Domain Service | context_examples 内置 DeepResearch / CodeReview / DataAnalysis Schema | 🟢 |
> | 8 | Blackboard | export_for_isolated_node() 父→子快照切片导出 | 🟢 |
> | 9 | Blackboard | import_from_isolated_node() 子→父回写 | 🟢 |
> | 10 | Infrastructure | PostgresAgentConfigInstanceRepo JSONB + socket 探测 + 自动降级 + OCC | 🟢 |
> | 11 | Infrastructure | agent_config_instances DB Model + 联合索引 | 🟢 |
> | 12 | API Router | agent_config REST 路由 (CRUD + list-visible ACL + resolve-context + set-default) | 🟢 |
> | 13 | Bug Fix | context.py configurable() 同时支持 default 和 default_factory | 🟢 |
> | 14 | Bug Fix | conditional_expr_engine ast.BinOp 名称修正 (Python 3.13+) | 🟢 |
> | 15 | Bug Fix | conditional_expr_engine 追加 USub/UAdd 白名单 | 🟢 |
> | 16 | Bug Fix | context_examples 子类 @dataclass 修复 | 🟢 |
> | 17 | Test | test_fusion_part2.py 14 个新单元测试 | 🟢 |
> | 18 | Test | 第二批 26 个新增单元测试 (总计 59 新增, 原有 557) | 🟢 |

### 🛠️ 增强 Domain Ports

- **SchedulerPort**: submit_run 追加 queue_policy / thread_id / priority 参数 — 融合 QueuePort 三种排队策略
- **ACLPort**: 追加 check_instance_access() / filter_instances() — 与 SharePolicy 协作的实例级 ACL

### 🆕 新增 Domain Services

- **ConditionalExpressionEvaluator**: AST 白名单安全求值器, DagNode.condition_expr 专用. 禁止 eval/exec/属性访问
- **DagExecutorV2**: 五种 ExecutionMode 统一路由的 DAG 执行引擎 (ISOLATED→SubagentExecutor, FEDERATED→FederationRouter, HANDOFF→HandOffSerializer, CONDITIONAL→ConditionalExpressionEvaluator)
- **HandOffSerializer**: HANDOFF 模式上下文序列化 (JSON 协议 + SHA256 幂等 handoff_id + schema_version=v1 向后兼容警告)
- **ExecutionModeValidator**: AgentManifest.supported_execution_modes 合法性校验 (3 组互斥对: isolated↔federated, isolated↔handoff, collaborative↔federated, validate_handoff() 运行时前驱校验)
- **context_examples**: DeepResearchContext / CodeReviewContext / DataAnalysisContext 内置 Schema 示例

### 📊 Blackboard 增强

- **export_for_isolated_node()**: ISOLATED 模式下父 → 子 Blackboard 快照切片导出 (可选 selected_keys, MAX_SNAPSHOT_BYTES=1MB 大小上限)
- **import_from_isolated_node()**: ISOLATED 模式下子 → 父 Blackboard 回写 (加 key_prefix 避免命名冲突)

### 💾 基础设施

- **PostgresAgentConfigInstanceRepo**: 生产级 JSONB 持久化 + socket 端口探测 (sqlite 直接放行, host/port 从 database_url 动态解析) + instance_id 统一 str 归一化 + 自动降级 InMemory + OCC 乐观锁 (expected_version / AgentConfigVersionConflictError)
- **AgentConfigInstance DB Model**: agent_config_instances 表 (agent_config_instances), 含 tenant_id+owner_user_id 联合索引

### 🌐 API Router

- **agent_config**: POST/GET/PUT/DELETE /agent-configs + POST /agent-configs/list-visible (ACL 过滤) + POST /agent-configs/{id}/resolve-context

### 🧪 单元测试

- **tests/unit/test_fusion_part2.py**: 14 个新测试覆盖 ConditionalExpressionEvaluator (安全求值 + 错误边界), ExecutionModeValidator (互斥对), HandOffSerializer (roundtrip + blackboard snapshot), Blackboard snapshot 方法 (导出/导入), 内置 Context Schema, DagExecutorV2 conditional 分支

### 🐛 Bug Fixes

- **context.py configurable()**: 同时支持 default 和 default_factory (之前只支持 default, 导致 list/dict 可变类型无法正确声明)
- **conditional_expr_engine.py ast.BinaryOp**: Python 3.13+ 正确名称为 ast.BinOp, 修正
- **conditional_expr_engine.py 缺 USub/UAdd**: 数值取负/取正运算未在白名单, 追加 operator.neg / operator.pos
- **context_examples.py 子类 @dataclass**: DeepResearchContext/CodeReviewContext/DataAnalysisContext 继承 BaseContext 时未加 @dataclass, 导致 configurable() 返回的 field 未被处理为实例字段

### 📊 测试指标

- 第二批新增 26 个单元测试 (第一批 33 + 第二批 26 = 59 新增, 原有 557)
- 全量 613 passed, 21 skipped (不含 postgres 依赖的 11 个 E2E/集成测试)

---



## [Unreleased] — 多Agent动态编排与自主规划融合升级

### ✨ 新增 (Phase 4/5/6: Dynamic Orchestration Stack)

- **复杂度判定双轨分层判定器** ():
  - LLM 置信度 ≥0.85 且与启发式分歧 ≥1 level 差时直接返回 llm 源
  - 新增 `agentportcore_complexity_fallback` metrics 埋点
- **三层 Agent 选择流水线**:
  - Layer A: Capability 粗筛 (router.py)
  - Layer B: Instance 规则过滤 (instance_selector.py, 接入 capability_graph 24h success_rate + runtime_load)
  - Layer C: LLM 逐节点分配 (dag_plan_builder_v2.py)
- **Replanner S1-S4 四策略框架** (, ):
  - 主路径优先 Replanner，原有 llm_replan 保留作 fallback
  - `execute_switch_agent` 修复：切换 Agent 时从 dag_session.instance_candidates 查找新默认实例
  - 新增 `_try_replanner_v2` / `_try_llm_replan_fallback` / `_publish_replan_event` 辅助函数
  - 埋点 `agentportcore_replan_strategy_selected` metrics
- **运行时 Agent 能力图谱** ():
  - 新增 `register_heartbeat` / `unregister` / `update_runtime_load` / `sweep_offline` / `list_instances`
  - 埋点 `agentportcore_runtime_registry_heartbeat` metrics
- **PlanMemory 双后端架构** ():
  - pgvector 优先 + 内存自动降级
  - 新增 `_hash_embedding` 确定性向量 (384 维, 与 pgvector 表结构对齐)
  - 埋点 `hit_pg` / `miss_pg_threshold` metrics
- **pgvector 持久化层**:
  - `PlanMemoryEntryORM` 模型 (postgres/models.py)
  - `PlanMemoryRepository` 仓库，原生 SQL `<=>` cosine 操作符 (plan_memory_repository.py)
  - Alembic migration: `w1x2y3z4a5b6_add_plan_memory_entries.py`
- **DagPlan 历史检索入口** ():
  - PlanMemory 检索 + 拓扑结构 refinement
  - 埋点 `agentportcore_dag_node_assignment_latency_ms` metrics
- **运行时 DagSession 扩展** ():
  - 新增 instance_candidates / user_query / last_error 三个字段供 Replanner 透传
- **后端状态 API**:
  - `GET /v1/dynamic/plan-memory/stats`
  - `GET /v1/dynamic/capability-graph/dump`
- **pytest 单元测试骨架**:
  - `test_capability_graph.py` (8 tests, 覆盖 heartbeat/record/sweep/rank/list)
  - `test_plan_memory.py` (7 tests, 覆盖 store/find/cosine/embedding)
  - pyproject.toml pytest 配置: testpaths/asyncio_mode/pythonpath

### 🐛 Bug Fix

- `run_executor.py::_execute_dag_plan`: `return final_output` 移到 post-hooks 之后，修复 `_record_dag_outcome_post_hooks` 永远不可达
- `instance_selector.py`: 打分公式接入 capability_graph 的 24h success_rate，替换原硬编码 success_rate_7d=0.0
- `replanner.py::execute_switch_agent`: 切换 Agent 时不再沿用旧的 config_instance_id
- **前端 admin-console**:
  - 新增 `DynamicOrchestration.vue` 动态编排状态面板 (PlanMemory stats + CapabilityGraph 实例表)
  - 新增 `/admin/dynamic` 路由
  - shared-lib portApi 新增 `getPlanMemoryStats` / `getCapabilityGraphDump`

## v0.4.0 — 2026-10-27

> **多 Agent 融合执行模型 (ExecutionMode Fusion)**
> 融合主-子隔离(方案①) + 平级黑板(方案②) + 联邦(方案④) + Handoff(方案⑥) → 统一五种 ExecutionMode 抽象.
> 骨架(AgentManifest) + 配置覆盖(config_overrides) + 共享策略(SharePolicy) → AgentConfigInstance 实例层.
> DagNode 增强支持条件分支、输入映射、输出键、thread_id 幂等标识.

### 🧱 新增 Domain Entities

- **ExecutionMode / ExecutionModeConfig**: 五模式枚举 + 默认约束(ISOLATED/COLLABORATIVE/FEDERATED/HANDOFF/CONDITIONAL)
- **BaseContext + configurable()**: 骨架配置 Schema, UI 驱动表单, role 过滤敏感字段
- **SharePolicy / ShareScope**: AgentConfigInstance 共享策略 (PRIVATE/DEPARTMENT/TENANT/PUBLIC)
- **AgentConfigInstance**: 骨架-实例中间层, 一个 AgentManifest 派生多用户级实例

### 🔧 增强现有 Entities

- **AgentManifest**: 新增 context_schema_slug / default_config / supported_execution_modes / is_subagent_capable
- **DagNode**: 新增 execution_mode / execution_mode_config / config_instance_id / input_mapping / output_key / verify_by / condition_expr / thread_id
- **DagSession**: 新增 parent_run_id / node_thread_ids / replan_round

### 🛠️ 新增 Domain Services

- **SubagentExecutor**: ISOLATED 模式执行器, SHA256 幂等 child_thread_id, 工具裁剪, 禁止嵌套
- **DagPlanBuilderV2 + ExecutionModeAssigner**: 增强 DAG 构建, 自动根据 AgentManifest 能力推荐 ExecutionMode

### 📦 新增 Ports + Infrastructure

- **AgentConfigInstancePort**: 配置实例 CRUD + ACL 过滤
- **QueuePort**: 三种排队策略(enqueue/reject/steer)
- **ContextRegistryPort**: BaseContext 子类动态注册
- **InMemoryAgentConfigInstanceRepo**: 开发/测试实现

### 🎯 新增 Application Layer

- **AgentConfigService**: 配置实例管理 Use Case (创建/解析/ACL 列表)

### ⚙️ deps.py 工厂扩展

- `get_subagent_executor()` / `get_dag_plan_builder_v2()` / `get_context_registry()` / `get_agent_config_instance_repo()` / `get_agent_config_service()`

### 🧪 单元测试

- `tests/unit/test_fusion_entities.py`: 20 个测试覆盖 ExecutionMode / BaseContext / SharePolicy / AgentConfigInstance / DagNode 增强 / DagSession
- `tests/unit/test_fusion_services.py`: 13 个测试覆盖 SubagentExecutor / ExecutionModeAssigner / DagPlanBuilderV2 / AgentConfigInstanceRepo

### 📝 文档更新

- **ARCHITECTURE.md**: 追加"多 Agent 融合执行模型 (ExecutionMode Fusion)"章节
- **CHANGELOG.md**: 本条目

### 🐛 Bug Fixes

- ruff RUF009 误报: configurable() 返回 field() 装饰器模式, 加入 pyproject.toml ignore
- AgentConfigInstance dataclass 字段顺序: 有默认值字段必须在无默认值字段之后

### 📊 测试指标

- 新增 33 个单元测试 (原有 557 + 33 = 590)
- 全量 639 passed (不含 postgres 依赖的 11 个 E2E/集成测试)
- ruff 全绿

---



## [Unreleased] — 多Agent动态编排与自主规划融合升级

### ✨ 新增 (Phase 4/5/6: Dynamic Orchestration Stack)

- **复杂度判定双轨分层判定器** ():
  - LLM 置信度 ≥0.85 且与启发式分歧 ≥1 level 差时直接返回 llm 源
  - 新增 `agentportcore_complexity_fallback` metrics 埋点
- **三层 Agent 选择流水线**:
  - Layer A: Capability 粗筛 (router.py)
  - Layer B: Instance 规则过滤 (instance_selector.py, 接入 capability_graph 24h success_rate + runtime_load)
  - Layer C: LLM 逐节点分配 (dag_plan_builder_v2.py)
- **Replanner S1-S4 四策略框架** (, ):
  - 主路径优先 Replanner，原有 llm_replan 保留作 fallback
  - `execute_switch_agent` 修复：切换 Agent 时从 dag_session.instance_candidates 查找新默认实例
  - 新增 `_try_replanner_v2` / `_try_llm_replan_fallback` / `_publish_replan_event` 辅助函数
  - 埋点 `agentportcore_replan_strategy_selected` metrics
- **运行时 Agent 能力图谱** ():
  - 新增 `register_heartbeat` / `unregister` / `update_runtime_load` / `sweep_offline` / `list_instances`
  - 埋点 `agentportcore_runtime_registry_heartbeat` metrics
- **PlanMemory 双后端架构** ():
  - pgvector 优先 + 内存自动降级
  - 新增 `_hash_embedding` 确定性向量 (384 维, 与 pgvector 表结构对齐)
  - 埋点 `hit_pg` / `miss_pg_threshold` metrics
- **pgvector 持久化层**:
  - `PlanMemoryEntryORM` 模型 (postgres/models.py)
  - `PlanMemoryRepository` 仓库，原生 SQL `<=>` cosine 操作符 (plan_memory_repository.py)
  - Alembic migration: `w1x2y3z4a5b6_add_plan_memory_entries.py`
- **DagPlan 历史检索入口** ():
  - PlanMemory 检索 + 拓扑结构 refinement
  - 埋点 `agentportcore_dag_node_assignment_latency_ms` metrics
- **运行时 DagSession 扩展** ():
  - 新增 instance_candidates / user_query / last_error 三个字段供 Replanner 透传
- **后端状态 API**:
  - `GET /v1/dynamic/plan-memory/stats`
  - `GET /v1/dynamic/capability-graph/dump`
- **pytest 单元测试骨架**:
  - `test_capability_graph.py` (8 tests, 覆盖 heartbeat/record/sweep/rank/list)
  - `test_plan_memory.py` (7 tests, 覆盖 store/find/cosine/embedding)
  - pyproject.toml pytest 配置: testpaths/asyncio_mode/pythonpath

### 🐛 Bug Fix

- `run_executor.py::_execute_dag_plan`: `return final_output` 移到 post-hooks 之后，修复 `_record_dag_outcome_post_hooks` 永远不可达
- `instance_selector.py`: 打分公式接入 capability_graph 的 24h success_rate，替换原硬编码 success_rate_7d=0.0
- `replanner.py::execute_switch_agent`: 切换 Agent 时不再沿用旧的 config_instance_id
- **前端 admin-console**:
  - 新增 `DynamicOrchestration.vue` 动态编排状态面板 (PlanMemory stats + CapabilityGraph 实例表)
  - 新增 `/admin/dynamic` 路由
  - shared-lib portApi 新增 `getPlanMemoryStats` / `getCapabilityGraphDump`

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



## [Unreleased] — 多Agent动态编排与自主规划融合升级

### ✨ 新增 (Phase 4/5/6: Dynamic Orchestration Stack)

- **复杂度判定双轨分层判定器** ():
  - LLM 置信度 ≥0.85 且与启发式分歧 ≥1 level 差时直接返回 llm 源
  - 新增 `agentportcore_complexity_fallback` metrics 埋点
- **三层 Agent 选择流水线**:
  - Layer A: Capability 粗筛 (router.py)
  - Layer B: Instance 规则过滤 (instance_selector.py, 接入 capability_graph 24h success_rate + runtime_load)
  - Layer C: LLM 逐节点分配 (dag_plan_builder_v2.py)
- **Replanner S1-S4 四策略框架** (, ):
  - 主路径优先 Replanner，原有 llm_replan 保留作 fallback
  - `execute_switch_agent` 修复：切换 Agent 时从 dag_session.instance_candidates 查找新默认实例
  - 新增 `_try_replanner_v2` / `_try_llm_replan_fallback` / `_publish_replan_event` 辅助函数
  - 埋点 `agentportcore_replan_strategy_selected` metrics
- **运行时 Agent 能力图谱** ():
  - 新增 `register_heartbeat` / `unregister` / `update_runtime_load` / `sweep_offline` / `list_instances`
  - 埋点 `agentportcore_runtime_registry_heartbeat` metrics
- **PlanMemory 双后端架构** ():
  - pgvector 优先 + 内存自动降级
  - 新增 `_hash_embedding` 确定性向量 (384 维, 与 pgvector 表结构对齐)
  - 埋点 `hit_pg` / `miss_pg_threshold` metrics
- **pgvector 持久化层**:
  - `PlanMemoryEntryORM` 模型 (postgres/models.py)
  - `PlanMemoryRepository` 仓库，原生 SQL `<=>` cosine 操作符 (plan_memory_repository.py)
  - Alembic migration: `w1x2y3z4a5b6_add_plan_memory_entries.py`
- **DagPlan 历史检索入口** ():
  - PlanMemory 检索 + 拓扑结构 refinement
  - 埋点 `agentportcore_dag_node_assignment_latency_ms` metrics
- **运行时 DagSession 扩展** ():
  - 新增 instance_candidates / user_query / last_error 三个字段供 Replanner 透传
- **后端状态 API**:
  - `GET /v1/dynamic/plan-memory/stats`
  - `GET /v1/dynamic/capability-graph/dump`
- **pytest 单元测试骨架**:
  - `test_capability_graph.py` (8 tests, 覆盖 heartbeat/record/sweep/rank/list)
  - `test_plan_memory.py` (7 tests, 覆盖 store/find/cosine/embedding)
  - pyproject.toml pytest 配置: testpaths/asyncio_mode/pythonpath

### 🐛 Bug Fix

- `run_executor.py::_execute_dag_plan`: `return final_output` 移到 post-hooks 之后，修复 `_record_dag_outcome_post_hooks` 永远不可达
- `instance_selector.py`: 打分公式接入 capability_graph 的 24h success_rate，替换原硬编码 success_rate_7d=0.0
- `replanner.py::execute_switch_agent`: 切换 Agent 时不再沿用旧的 config_instance_id
- **前端 admin-console**:
  - 新增 `DynamicOrchestration.vue` 动态编排状态面板 (PlanMemory stats + CapabilityGraph 实例表)
  - 新增 `/admin/dynamic` 路由
  - shared-lib portApi 新增 `getPlanMemoryStats` / `getCapabilityGraphDump`

## v0.2.0 — 2026-10-20

> **CAS Lease 分布式调度 + DAG Wave 编排 + 端口-适配器架构固化**
> 三层端口-适配器架构升级：adapter→application→domain(stable+dynamic) 硬边界铁律

### 🏗️ 架构升级

- **三层端口-适配器固化**: contracts + adapter + application + domain(stable+dynamic) + apps
- **端口-适配器领域内核**: domain(纯 Protocol) / infrastructure(适配器) 严格分离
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



## [Unreleased] — 多Agent动态编排与自主规划融合升级

### ✨ 新增 (Phase 4/5/6: Dynamic Orchestration Stack)

- **复杂度判定双轨分层判定器** ():
  - LLM 置信度 ≥0.85 且与启发式分歧 ≥1 level 差时直接返回 llm 源
  - 新增 `agentportcore_complexity_fallback` metrics 埋点
- **三层 Agent 选择流水线**:
  - Layer A: Capability 粗筛 (router.py)
  - Layer B: Instance 规则过滤 (instance_selector.py, 接入 capability_graph 24h success_rate + runtime_load)
  - Layer C: LLM 逐节点分配 (dag_plan_builder_v2.py)
- **Replanner S1-S4 四策略框架** (, ):
  - 主路径优先 Replanner，原有 llm_replan 保留作 fallback
  - `execute_switch_agent` 修复：切换 Agent 时从 dag_session.instance_candidates 查找新默认实例
  - 新增 `_try_replanner_v2` / `_try_llm_replan_fallback` / `_publish_replan_event` 辅助函数
  - 埋点 `agentportcore_replan_strategy_selected` metrics
- **运行时 Agent 能力图谱** ():
  - 新增 `register_heartbeat` / `unregister` / `update_runtime_load` / `sweep_offline` / `list_instances`
  - 埋点 `agentportcore_runtime_registry_heartbeat` metrics
- **PlanMemory 双后端架构** ():
  - pgvector 优先 + 内存自动降级
  - 新增 `_hash_embedding` 确定性向量 (384 维, 与 pgvector 表结构对齐)
  - 埋点 `hit_pg` / `miss_pg_threshold` metrics
- **pgvector 持久化层**:
  - `PlanMemoryEntryORM` 模型 (postgres/models.py)
  - `PlanMemoryRepository` 仓库，原生 SQL `<=>` cosine 操作符 (plan_memory_repository.py)
  - Alembic migration: `w1x2y3z4a5b6_add_plan_memory_entries.py`
- **DagPlan 历史检索入口** ():
  - PlanMemory 检索 + 拓扑结构 refinement
  - 埋点 `agentportcore_dag_node_assignment_latency_ms` metrics
- **运行时 DagSession 扩展** ():
  - 新增 instance_candidates / user_query / last_error 三个字段供 Replanner 透传
- **后端状态 API**:
  - `GET /v1/dynamic/plan-memory/stats`
  - `GET /v1/dynamic/capability-graph/dump`
- **pytest 单元测试骨架**:
  - `test_capability_graph.py` (8 tests, 覆盖 heartbeat/record/sweep/rank/list)
  - `test_plan_memory.py` (7 tests, 覆盖 store/find/cosine/embedding)
  - pyproject.toml pytest 配置: testpaths/asyncio_mode/pythonpath

### 🐛 Bug Fix

- `run_executor.py::_execute_dag_plan`: `return final_output` 移到 post-hooks 之后，修复 `_record_dag_outcome_post_hooks` 永远不可达
- `instance_selector.py`: 打分公式接入 capability_graph 的 24h success_rate，替换原硬编码 success_rate_7d=0.0
- `replanner.py::execute_switch_agent`: 切换 Agent 时不再沿用旧的 config_instance_id
- **前端 admin-console**:
  - 新增 `DynamicOrchestration.vue` 动态编排状态面板 (PlanMemory stats + CapabilityGraph 实例表)
  - 新增 `/admin/dynamic` 路由
  - shared-lib portApi 新增 `getPlanMemoryStats` / `getCapabilityGraphDump`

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



## [Unreleased] — 多Agent动态编排与自主规划融合升级

### ✨ 新增 (Phase 4/5/6: Dynamic Orchestration Stack)

- **复杂度判定双轨分层判定器** ():
  - LLM 置信度 ≥0.85 且与启发式分歧 ≥1 level 差时直接返回 llm 源
  - 新增 `agentportcore_complexity_fallback` metrics 埋点
- **三层 Agent 选择流水线**:
  - Layer A: Capability 粗筛 (router.py)
  - Layer B: Instance 规则过滤 (instance_selector.py, 接入 capability_graph 24h success_rate + runtime_load)
  - Layer C: LLM 逐节点分配 (dag_plan_builder_v2.py)
- **Replanner S1-S4 四策略框架** (, ):
  - 主路径优先 Replanner，原有 llm_replan 保留作 fallback
  - `execute_switch_agent` 修复：切换 Agent 时从 dag_session.instance_candidates 查找新默认实例
  - 新增 `_try_replanner_v2` / `_try_llm_replan_fallback` / `_publish_replan_event` 辅助函数
  - 埋点 `agentportcore_replan_strategy_selected` metrics
- **运行时 Agent 能力图谱** ():
  - 新增 `register_heartbeat` / `unregister` / `update_runtime_load` / `sweep_offline` / `list_instances`
  - 埋点 `agentportcore_runtime_registry_heartbeat` metrics
- **PlanMemory 双后端架构** ():
  - pgvector 优先 + 内存自动降级
  - 新增 `_hash_embedding` 确定性向量 (384 维, 与 pgvector 表结构对齐)
  - 埋点 `hit_pg` / `miss_pg_threshold` metrics
- **pgvector 持久化层**:
  - `PlanMemoryEntryORM` 模型 (postgres/models.py)
  - `PlanMemoryRepository` 仓库，原生 SQL `<=>` cosine 操作符 (plan_memory_repository.py)
  - Alembic migration: `w1x2y3z4a5b6_add_plan_memory_entries.py`
- **DagPlan 历史检索入口** ():
  - PlanMemory 检索 + 拓扑结构 refinement
  - 埋点 `agentportcore_dag_node_assignment_latency_ms` metrics
- **运行时 DagSession 扩展** ():
  - 新增 instance_candidates / user_query / last_error 三个字段供 Replanner 透传
- **后端状态 API**:
  - `GET /v1/dynamic/plan-memory/stats`
  - `GET /v1/dynamic/capability-graph/dump`
- **pytest 单元测试骨架**:
  - `test_capability_graph.py` (8 tests, 覆盖 heartbeat/record/sweep/rank/list)
  - `test_plan_memory.py` (7 tests, 覆盖 store/find/cosine/embedding)
  - pyproject.toml pytest 配置: testpaths/asyncio_mode/pythonpath

### 🐛 Bug Fix

- `run_executor.py::_execute_dag_plan`: `return final_output` 移到 post-hooks 之后，修复 `_record_dag_outcome_post_hooks` 永远不可达
- `instance_selector.py`: 打分公式接入 capability_graph 的 24h success_rate，替换原硬编码 success_rate_7d=0.0
- `replanner.py::execute_switch_agent`: 切换 Agent 时不再沿用旧的 config_instance_id
- **前端 admin-console**:
  - 新增 `DynamicOrchestration.vue` 动态编排状态面板 (PlanMemory stats + CapabilityGraph 实例表)
  - 新增 `/admin/dynamic` 路由
  - shared-lib portApi 新增 `getPlanMemoryStats` / `getCapabilityGraphDump`

## v0.3.0 — 2026-10-21

> **三层端口-适配器架构固化 + 双核心 9 端口组完整落地 + Adapter 层 + DeepAgents 集成**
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
- **集成测试 14 个测试类**: TestStableDomainAccessControl / TestQuotaMultiDimension / TestHumanReviewAutoAssign / TestSemanticDecomposeComplexityDriven / TestCircuitBreaker(新增半开状态机) / TestLangGraphWaveParallel / TestInterventionEvaluationChain / TestCollaborationFederation / TestFullPortAdapterPipeline

### 📦 依赖管理

- **新增 deepagents==0.7.29**: 多 Agent 联邦深度编排
- **新增 ClockPort**: 时间源抽象解耦

### 🐛 关键修复

- ComplexityEstimator `.estimate()` → `.assess()` (port_group_impl 方法名修复)
- Integration Test `[0.0]*4995` 时间戳 → `time.time()-100` 真实时间戳
- orchestrator.py 完全向后兼容 (re-export 旧 BuildPlanInput/DagPlanBuilder/FederationRouter)
- FederationRouter.route_node 保持返回 None 旧行为 + 新增 route_task 带 fallback

- **BUG FIX: agent_config router 未注册到 API_ROUTERS**: `routers/__init__.py` 中遗漏了 `agent_config_router` 的 import 和注册, 导致所有 `/v1/agent-configs/*` 端点返回 404 Not Found
- **BUG FIX: AgentConfigService 缺失 await**: `create_instance`, `get_instance`, `list_visible`, `resolve_context` 四个方法直接返回 port 调用结果而不是 await, 当 port 实现为 async 时导致 `'coroutine' object has no attribute` 错误
- **BUG FIX: InMemoryAgentConfigInstanceRepo 方法签名不匹配 Port 接口**: 8 个端口方法声明为 `async def` 但实现为普通 `def`, 当 service 层 await 时导致 `'AgentConfigInstance' object can't be awaited` 错误; 统一改为 `async def` 并在所有直接调用处加 asyncio.run 包装