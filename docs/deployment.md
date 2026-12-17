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
│  │   ── 35 Alembic migrations (48 表全覆盖)         │   │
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

## 三、本地 K8s 一键部署 (kind / kubeadm · docker-desktop)

> 本地集群部署的**唯一入口**是 `scripts/k8s-deploy.sh`（单一事实源）。它基于 `deploy/k8s/*.yaml` 原始 manifest，自动完成「镜像构建 → 分发到所有节点 → 占位符渲染 → ConfigMap 注入 → 按序 apply → 等待就绪 → 健康验证」全流程，**不使用 Helm**（Helm Chart 见第五章，用于生产 API/Worker 分离部署）。
>
> 脚本**自动识别集群类型**并切换镜像分发策略：
> - **kind 节点**（节点是 docker 容器，可 `docker exec` 进入）→ 走 `docker save | ctr -n k8s.io images import` 把镜像导入每个节点；
> - **kubeadm / docker-desktop 节点**（节点非 docker 容器）→ 跳过导入。其中 Docker Desktop 内置 K8s（底层即 kubeadm 单节点集群）与宿主机 Docker **共享镜像仓库**，本机构建/已有的镜像节点直接可用；纯 kubeadm 多节点集群则由 kubelet 按 `imagePullPolicy` 远程拉取（需确保节点能访问镜像源，或预先 `docker load` 到各节点）。

### 3.1 前置：准备集群

脚本本身不创建集群，需先有一个 k8s 集群并将 `kubectl` context 指向它。支持以下两种本地集群：

#### 3.1.1 kind（多节点容器集群）

本项目在 3 节点 kind 集群（控制面 + 2 worker）上验证：

```bash
# 1. 安装依赖 (macOS)
brew install kind kubectl docker   # docker 用 Docker Desktop

# 2. 创建 3 节点 kind 集群 (可配国内镜像 mirror，避免基础镜像拉取失败)
cat > /tmp/kind-cluster.yaml <<'EOF'
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
name: desktop
nodes:
  - role: control-plane
  - role: worker
  - role: worker
EOF
kind create cluster --config /tmp/kind-cluster.yaml

# 3. 确认 context 与节点就绪
kubectl config current-context        # 期望 kind-desktop
kubectl get nodes                     # 期望 3 个 Ready 节点
```

> kind 集群数据存于 docker 容器（`desktop-control-plane` / `desktop-worker` / `desktop-worker2`）。`kind delete cluster --name desktop` 可销毁整个集群。

#### 3.1.2 kubeadm · Docker Desktop（单节点，开箱即用）

Docker Desktop 内置的 Kubernetes 底层就是 kubeadm 搭建的单节点集群，与宿主机 Docker **共享镜像仓库**，本机构建/已有的镜像节点直接可用，无需任何镜像分发操作，是本地最快的部署方式：

```bash
# 1. Docker Desktop → Settings → Kubernetes → 勾选 Enable Kubernetes → Apply & Restart
#    (首次启用会自动拉取 k8s 组件镜像，需数分钟)

# 2. 确认 context 与节点就绪
kubectl config current-context        # 期望 docker-desktop
kubectl get nodes                     # 期望 1 个 Ready 节点 (docker-desktop)
```

> 纯 kubeadm 多节点集群（VM / 物理机）同样支持：确保 `kubectl` context 指向它，并保证各节点能拉取到 `deploy/k8s/*.yaml` 中声明的镜像（默认基础镜像走阿里云 mirror，`spicedb/opa/tempo/otel` 走官方源）。

### 3.2 启动 / 部署

> **一键启动完整全栈**（核心引擎 + 可观测性 + UI 层），推荐直接执行：
>
> ```bash
> scripts/k8s-deploy.sh --with-ui
> ```
>
> 部署完成后，按脚本输出提示或 [3.7 访问入口](#37-访问入口nodeport) 打开产品与控制台。脚本幂等，已运行的服务会自动跳过，可安全重复执行。

完整命令矩阵：

```bash
# 一键启动完整全栈: 核心引擎 + 可观测性 + UI 层 (product-a 后端 + frontend 统一前端入口)
scripts/k8s-deploy.sh --with-ui

# 默认: 仅部署核心引擎栈 (api + worker + postgres/redis/minio/opa/spicedb/authz) + 可观测性 (不含 UI)
scripts/k8s-deploy.sh

# 强制重新构建应用镜像 (api/worker; 配合 --with-ui 时同时重建 product-a/frontend)
scripts/k8s-deploy.sh --rebuild
scripts/k8s-deploy.sh --with-ui --rebuild
```

脚本内部执行顺序（幂等，可重复执行）：

1. `build_app_images` — 本地构建 `agentportcore:slim` → `api:local` / `worker:local`（`--with-ui` 时含 `product-a:local` / `frontend:local`），已存在则跳过
2. `load_images_to_nodes` — 自动按节点类型分发：kind 节点走 `docker save | ctr -n k8s.io images import` 导入；kubeadm / docker-desktop 节点跳过（依赖本机镜像共享或 kubelet 远程拉取）。`--rebuild` 会先清理 kind 节点中同 tag 的旧应用镜像强制重导
3. `render_manifests` — 拷贝 `deploy/k8s/*.yaml` 到临时目录，用 `sed` 把 `__IMAGE_*__` 占位符替换为真实镜像 tag
4. `apply_configmaps` — 从仓库文件创建 ConfigMap（pg-init-sql / otel / prometheus / tempo / grafana 等），并导入 `.env` 生成 `agentportcore-dotenv`
5. `deploy_core` — 按序 apply：`00-namespace` → `01-config` → 基础设施 → authz → migration Job → api/worker，逐步 `rollout status` 等待就绪
6. `deploy_observability` — apply otel-collector / tempo / prometheus / grafana
7. `verify` — 先试 NodePort `:30050/health`（docker-desktop 的 NodePort 经 Docker Desktop 转发可直接访问；kind + mac 下常不可达），失败则自动 port-forward 验证

### 3.3 用环境变量覆盖镜像 tag

所有镜像均可用同名环境变量覆盖（脚本 `default` 取值），便于指定唯一 tag 做滚动更新：

| 变量 | 默认值 |
|------|--------|
| `IMG_API` | `agentportcore/api:local` |
| `IMG_WORKER` | `agentportcore/worker:local` |
| `IMG_PRODUCT_A` | `agentportcore/product-a:local` |
| `IMG_FRONTEND` | `agentportcore/frontend:local` |
| `IMG_PARADEDB` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/paradedb:18` |
| `IMG_REDIS` / `IMG_MINIO` / `IMG_PROM` / `IMG_GRAFANA` | 阿里云 mirror 对应 tag |
| `IMG_SPICEDB` / `IMG_OPA` / `IMG_TEMPO` / `IMG_OTEL` | 官方源 tag |

```bash
# 示例: 用指定 tag 部署 (镜像需已构建并分发到节点)
IMG_API=agentportcore/api:fix-time3 IMG_WORKER=agentportcore/worker:fix-time3 scripts/k8s-deploy.sh
```

> 基础组件镜像（paradedb/redis/minio/prometheus/grafana）默认走阿里云 mirror；`spicedb/opa/tempo/otel` 默认走官方源，若官方源拉取失败请预先 `docker pull` 到本地，脚本会自动分发到节点。

### 3.4 查看状态

```bash
scripts/k8s-deploy.sh --status
# 等价于: kubectl -n agentportcore get deploy,svc,pods,pvc
```

### 3.5 停止（保留配置与数据，可恢复）

Kubernetes（以下简称 **K8s**，开源容器编排系统）没有原生「stop」语义，等价操作是把 Deployment 副本数缩到 0——**保留 Deployment 定义与 PVC 数据**，需要时一键恢复：

```bash
# 停止所有服务 (副本缩 0，数据保留在 PVC)
kubectl -n agentportcore scale deployment --replicas=0 --all

# 只停止应用层，保留基础设施 (postgres/redis/minio/opa/spicedb)
kubectl -n agentportcore scale deployment -l app.kubernetes.io/part-of=agentportcore --replicas=0

# 恢复 (重新拉起所有副本)
kubectl -n agentportcore scale deployment --replicas=1 --all

# 或单独恢复某个服务
kubectl -n agentportcore scale deployment/api --replicas=1
kubectl -n agentportcore scale deployment/worker --replicas=1
```

> 注意：`migration-runner` 是一次性 Job，不在 `scale --all` 范围内；worker 无健康探针，以日志判断是否启动完成。

### 3.6 删除 / 卸载

```bash
# 一键删除整个 namespace (含所有 Deployment / Service / ConfigMap / Secret / PVC 数据)
scripts/k8s-deploy.sh --down
# 等价于: kubectl delete namespace agentportcore --ignore-not-found --wait=false

# 确认已删除
kubectl get ns agentportcore        # 期望 NotFound
```

若只想删除应用层但**保留 namespace 与基础设施数据**：

```bash
kubectl -n agentportcore delete deployment api worker product-a frontend authz-service --ignore-not-found
kubectl -n agentportcore delete job migration-runner --ignore-not-found
# 保留 postgres / redis / minio 等基础设施及其 PVC
```

### 3.7 访问入口（NodePort）

`deploy/k8s` 为各服务暴露 NodePort。**docker-desktop（kubeadm）集群下，NodePort 经 Docker Desktop 转发可直接用 `http://localhost:<port>` 访问**；kind + macOS 下 NodePort 常不可达，改用本节末尾的 `kubectl port-forward`。

#### 3.7.1 业务入口（产品 / 控制台）

`frontend` 是 nginx 统一前端入口（NodePort `30080`），同时托管产品前端与控制台，并反向代理后端 API，是日常浏览器访问的**唯一入口**：

| 入口 | 完整地址 | 说明 | 凭据 |
|------|----------|------|------|
| 产品（Product A） | http://localhost:30080 | nginx 根路径 `/`，AI 对话产品前端 | `user123` / `user123` |
| 控制台（AgentHexCore） | http://localhost:30080/admin/ | 引擎管理后台，路径前缀 `/admin/` | `admin123` / `admin123` |
| frontend 健康检查 | http://localhost:30080/healthz | nginx 存活探针，返回 `ok` | — |

> `frontend` 内部 nginx 路由：`/` → 产品前端；`/admin/` → 控制台；`/api/engine/` → 反代引擎 API；`/api/product/` → 反代 product-a 后端。浏览器访问产品/控制台时，前端经这些前缀调用后端，无需直连后端端口。

#### 3.7.2 后端 API 入口

| 服务 | NodePort | 完整地址 | 说明 | 凭据 |
|------|----------|----------|------|------|
| Engine API | `30050` | http://localhost:30050 | 引擎 REST API，健康检查 `/health`，Swagger 文档 `/docs` | — |
| Authz | `30052` | http://localhost:30052 | 鉴权服务，健康检查 `/healthz` | — |
| Product-A 后端 | `30085` | http://localhost:30085 | product-a BFF/后端 API，健康检查 `/health`，Swagger `/docs`、`/openapi.json` | — |

> `product-a`（30085）是后端 API 服务，根路径 `/` 返回 404 属正常（仅暴露 `/health`、`/docs` 等 API 路由）；产品前端页面统一由 `frontend`（30080）托管。

#### 3.7.3 可观测性 / 基础设施入口

| 服务 | NodePort | 完整地址 | 说明 | 凭据 |
|------|----------|----------|------|------|
| Grafana | `30030` | http://localhost:30030 | 监控面板 | `admin123` / `admin123` |
| Prometheus | `30090` | http://localhost:30090 | 指标查询 | — |
| Tempo | `30084` | http://localhost:30084 | 链路追踪 | — |
| MinIO 控制台 | `30901` | http://localhost:30901 | 对象存储控制台 | `agentportcore` / `agentportcore` |
| OPA | `30081` | http://localhost:30081 | 策略引擎 | — |
| SpiceDB | `30082` | http://localhost:30082 | 权限图 | token: `spicedb-dev-key` |

```bash
# macOS + kind 下 NodePort 常不可达，用端口转发 (docker-desktop 可省略)
kubectl -n agentportcore port-forward svc/frontend 30080:80 &       # 产品/控制台
kubectl -n agentportcore port-forward svc/agentportcore-api 5050:5050 &
kubectl -n agentportcore port-forward svc/grafana 3000:3000 &

# 排错常用
kubectl -n agentportcore logs -l app=api --tail=100 -f
kubectl -n agentportcore describe pod -l app=worker
kubectl -n agentportcore get pods -o wide
```


## 四、本地 Docker Compose 一键部署 (单主机 · docker compose)

> 单主机部署的**唯一入口**是 `scripts/compose-deploy.sh`，与第三章 `k8s-deploy.sh` 对称，**镜像地址 / 版本完全统一**（paradedb / redis / minio / prometheus / grafana 走阿里云 mirror，spicedb / opa / tempo / otel 走官方源）。脚本自动完成「基础镜像构建 → 服务构建 → 按依赖启动 → 等待就绪 → 健康验证 → 入口打印」全流程。默认即包含完整全栈：前端 + 后端 + 基础设施 + 可观测性 + Langfuse，**无需额外参数**。

### 4.1 前置依赖

| 依赖 | 版本 | 说明 |
| --- | --- | --- |
| Docker | ≥ 24 | 含 docker compose v2 插件 |
| docker compose | ≥ 2.20 | `docker compose version` 确认 |

> 镜像均为本地已有 / 阿里云 mirror，无需翻墙。首次运行会自动构建 `agentportcore:slim` 基础镜像及各服务镜像（后续缓存命中，秒级）。

### 4.2 一键部署

```bash
# 一键部署完整全栈 (前端 + 后端 + 基础设施 + 可观测性 + Langfuse)
scripts/compose-deploy.sh

# 强制重新构建应用镜像 (代码变更后)
scripts/compose-deploy.sh --rebuild
```

> 初始化说明：`migration-runner` 调用 `db_manager.ensure_initialized()`，与 k8s 侧完全一致 —— 执行 Alembic `upgrade head`；链根 `bootstrap_orm_base` 以 `Base.metadata.create_all(checkfirst=True)` 在空库上一次性幂等建出全部 ORM 表（含单行 `unified_config`/`unified_runtime_config`），后续增量迁移经 `alembic/idempotent.py` 的存在性守卫跳过与已建结构重复的 DDL，全新空库可原生执行到 head。若 Alembic 异常，仍回退 `create_all` + `stamp head` 作为安全网。

### 4.3 查看状态 / 日志 / 卸载

```bash
scripts/compose-deploy.sh --status          # 查看服务状态
docker compose logs -f agentportcore-api    # 查看某服务日志

scripts/compose-deploy.sh --down            # 停止并移除容器 (保留数据卷, 可恢复)
scripts/compose-deploy.sh --down -v         # 停止并移除容器 + 清空数据卷 (重置数据)
```

### 4.4 访问入口（端口映射，直接 localhost 访问）

| 入口 | 地址 | 凭据 |
| --- | --- | --- |
| 产品 (Product A) | http://localhost | user123 / user123 |
| 控制台 (AgentHex) | http://localhost/admin/ | admin123 / admin123 |
| API 健康检查 | http://localhost:5050/health | — |
| API / Swagger | http://localhost:5050/docs | — |
| Authz | http://localhost:5052/healthz | — |
| Product-A 后端 | http://localhost:8080/health | admin123 / admin123 |
| MinIO 控制台 | http://localhost:9001 | agentportcore / agentportcore |
| Grafana | http://localhost:3000 | admin123 / admin123 |
| Prometheus | http://localhost:9091 | — |
| Tempo | http://localhost:3200 | — |
| OPA | http://localhost:8181 | — |
| SpiceDB | http://localhost:8443 | token: spicedb-dev-key |
| Langfuse | http://localhost:3001 | admin123@qq.com / admin123@ |

### 4.5 与 K8s 部署的差异

| 维度 | Docker Compose | K8s (kind / docker-desktop) |
| --- | --- | --- |
| 适用场景 | 单主机开发 / 演示 | 多节点 / 生产演练 |
| UI 层 | 默认部署（含 product-a + frontend） | 需加 `--with-ui` |
| 访问方式 | localhost 端口直连 | NodePort 或 port-forward |
| 镜像分发 | 本地构建直接用 | 需 load 到各节点 |
| 数据库初始化 | `ensure_initialized()`（Alembic `upgrade head` 为主，create_all 兜底） | 同左 |

## 五、API / Worker 分离部署

### 5.1 API Gateway (对外暴露)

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

### 5.2 Worker Pool (内部)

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

### 5.3 Controller (单实例，watch CRDs)

```bash
helm upgrade --install agentportcore-controller deploy/helm/agentportcore \
  --namespace agentportcore --create-namespace \
  --set api.replicaCount=0 \
  --set worker.replicaCount=0 \
  --set controller.enabled=true \
  --set controller.replicaCount=1
```

## 六、CRD 使用示例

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

## 七、Helm Values.yaml 全参数注释表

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

## 八、CAS 租约抢占 · Worker 故障转移

```
Worker-1 acquire_lease("run-001", lease_timeout=30s) → ✅ owner
Worker-2 acquire_lease("run-001")                    → ❌ CAS fail
[Worker-1 crashes, lease expires at t=30s]
Worker-2 acquire_lease("run-001")                    → ✅ stale lease reclaimed
```

**关键保证**：Postgres `UPDATE ... WHERE owner IS NULL OR lease_expires_at < NOW()` 在多 worker 并发下**恰好一个成功**。集成测试验证了 3  workers 竞态 → 1 成功 2 失败。

## 九、Observability 一键启动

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

## 十、DB Migration 管理

### 10.1 基本命令

```bash
make migration-new MSG="add new table"  # 创建新 revision (autogenerate)
make migration-head                     # 查看当前版本
make migration-up                       # 升级到 head
make migration-down                     # 回滚 1 个
make migration-downgrade-all            # 清空 (开发用)
make migration-check                    # CI 校验: 所有 migration 有真实 DDL
```

### 10.2 完整 Revision ↔ 语义对照表 (20 步)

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

### 10.3 完整链路图 (20 步)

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

### 10.4 回滚策略 (Downgrade)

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

### 10.5 Schema 关键设计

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

### 10.6 生产安全加固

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


## 十一、CI/CD Pipeline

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

## 十二、Makefile 常用命令 (60 个)

| 分类 | 命令 | 用途 |
|------|------|------|
| 一键部署 | `make compose-up` / `compose-down` | Docker Compose 全栈（推荐，自动构建 + 健康检查 + 兜底拉起） |
| 一键部署 | `make k8s-up` / `k8s-up-ui` / `k8s-down` | K8s 全栈（kubeadm / kind / docker-desktop 自适应） |
| 开发 | `make dev-up` / `dev-down` | docker compose 本地开发 |
| 测试 | `make test` / `make test-integration` | pytest |
| Helm | `make helm-install` / `helm-uninstall` / `helm-lint` | K8s 部署 |
| 构建 | `make docker-build` / `docker-push` | 多阶段镜像 |
| Migration | `make migration-up` / `migration-down` | Alembic |
| Observability | `make obs-up` / `obs-down` | Prometheus + Grafana |
| OpenAPI | `make openapi-gen` / `openapi-check` | FastAPI spec |
| Chaos | `make chaos-test` | CAS lease failover 模拟 |
| Pre-commit | `make pre-commit-install` / `pre-commit-run` | hooks |

## 十三、多租户 RLS 架构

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
## 十四、pgvector 向量持久化 (PlanMemory)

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