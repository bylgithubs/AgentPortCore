#!/usr/bin/env bash
# AgentPortCore k8s 一键部署脚本 (兼容 kind 与 kubeadm / docker-desktop 集群)
# 用法:
#   scripts/k8s-deploy.sh              # 部署核心引擎栈 + 可观测性
#   scripts/k8s-deploy.sh --with-ui    # 额外部署 product-a + frontend (需其镜像本地已存在)
#   scripts/k8s-deploy.sh --rebuild    # 强制重新构建 api/worker 镜像
#   scripts/k8s-deploy.sh --status     # 查看部署状态
#   scripts/k8s-deploy.sh --down       # 删除整个 namespace
set -euo pipefail

NS="${APC_K8S_NS:-agentportcore}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
K8S_DIR="$ROOT/deploy/k8s"
RENDER_DIR="$(mktemp -d /tmp/apc-k8s.XXXXXX)"
trap 'rm -rf "$RENDER_DIR"' EXIT

# 镜像默认值 (可用同名环境变量覆盖)
IMG_PARADEDB="${IMG_PARADEDB:-registry.cn-shenzhen.aliyuncs.com/bylaliyun/paradedb:18}"
IMG_REDIS="${IMG_REDIS:-registry.cn-shenzhen.aliyuncs.com/bylaliyun/redis:7-alpine}"
IMG_MINIO="${IMG_MINIO:-registry.cn-shenzhen.aliyuncs.com/bylaliyun/minio:alpine-20251015}"
# original: authzed/spicedb:v1.57.1
IMG_SPICEDB="${IMG_SPICEDB:-registry.cn-shenzhen.aliyuncs.com/bylaliyun/spicedb:v1.57.1}"
# original: openpolicyagent/opa:1.23.0
IMG_OPA="${IMG_OPA:-registry.cn-shenzhen.aliyuncs.com/bylaliyun/opa:1.23.0}"
IMG_API="${IMG_API:-agentportcore/api:local}"
IMG_WORKER="${IMG_WORKER:-agentportcore/worker:local}"
IMG_PROM="${IMG_PROM:-registry.cn-shenzhen.aliyuncs.com/bylaliyun/prometheus:v3.16.0}"
IMG_GRAFANA="${IMG_GRAFANA:-registry.cn-shenzhen.aliyuncs.com/bylaliyun/grafana:13.2-slim}"
# original: grafana/tempo:latest
IMG_TEMPO="${IMG_TEMPO:-registry.cn-shenzhen.aliyuncs.com/bylaliyun/tempo:main-fe73c1d-2558-1}"
# original: otel/opentelemetry-collector-contrib:latest
IMG_OTEL="${IMG_OTEL:-registry.cn-shenzhen.aliyuncs.com/bylaliyun/opentelemetry-collector-contrib:0.168.0-nightly.d6ea30a}"
IMG_PRODUCT_A="${IMG_PRODUCT_A:-agentportcore/product-a:local}"
IMG_FRONTEND="${IMG_FRONTEND:-agentportcore/frontend:local}"

WITH_UI=0
REBUILD=0
for arg in "$@"; do
  case "$arg" in
    --with-ui) WITH_UI=1 ;;
    --rebuild) REBUILD=1 ;;
    --status) CMD=status ;;
    --down) CMD=down ;;
    -h|--help)
      sed -n '2,12p' "$0"; exit 0 ;;
  esac
done
CMD="${CMD:-deploy}"

c_blue=$'\033[1;34m'; c_green=$'\033[1;32m'; c_yellow=$'\033[1;33m'; c_red=$'\033[1;31m'; c_off=$'\033[0m'
info()  { echo "${c_blue}[INFO]${c_off} $*"; }
ok()    { echo "${c_green}[OK]${c_off}   $*"; }
warn()  { echo "${c_yellow}[WARN]${c_off} $*"; }
err()   { echo "${c_red}[ERR]${c_off}  $*" >&2; }

need() { command -v "$1" >/dev/null 2>&1 || { err "缺少依赖: $1"; exit 1; }; }

preflight() {
  need kubectl; need docker
  info "当前 k8s context: $(kubectl config current-context)"
  info "节点:"; kubectl get nodes --no-headers
  local n; n="$(node_names)"
  local kind_cnt=0 other_cnt=0
  for node in $n; do
    if node_is_kind_container "$node"; then kind_cnt=$((kind_cnt+1)); else other_cnt=$((other_cnt+1)); fi
  done
  info "集群镜像分发模式: kind 容器节点 ${kind_cnt} 个 (ctr 导入), 非 kind 节点 ${other_cnt} 个 (本机共享/远程拉取)"
}

image_local_exists() { docker image inspect "$1" >/dev/null 2>&1; }

build_app_images() {
  local built=0
  if [[ "$REBUILD" == "1" ]] || ! image_local_exists agentportcore:slim; then
    info "构建基础镜像 agentportcore:slim ..."
    docker build -f "$ROOT/engine/Dockerfile.slim" -t agentportcore:slim "$ROOT" >/dev/null
    built=1
  fi
  if [[ "$REBUILD" == "1" ]] || ! image_local_exists "$IMG_API"; then
    info "构建应用镜像 $IMG_API ..."
    docker build -f "$ROOT/engine/Dockerfile.api" -t "$IMG_API" "$ROOT" >/dev/null
    built=1
  fi
  if [[ "$REBUILD" == "1" ]] || ! image_local_exists "$IMG_WORKER"; then
    info "构建应用镜像 $IMG_WORKER ..."
    docker build -f "$ROOT/engine/Dockerfile.worker" -t "$IMG_WORKER" "$ROOT" >/dev/null
    built=1
  fi
  if [[ "$WITH_UI" == "1" ]]; then
    if [[ "$REBUILD" == "1" ]] || ! image_local_exists "$IMG_PRODUCT_A"; then
      info "构建 product-a 镜像 $IMG_PRODUCT_A (基于 agentportcore:slim)..."
      docker build -f "$ROOT/apps/product_a/Dockerfile" -t "$IMG_PRODUCT_A" "$ROOT" >/dev/null
    fi
    if [[ "$REBUILD" == "1" ]] || ! image_local_exists "$IMG_FRONTEND"; then
      info "构建 frontend 镜像 $IMG_FRONTEND (依赖 node:27.0.0-alpha.0.3.0-alpine3.24 + nginx:1.31.7-alpine3.24)..."
      docker build -f "$ROOT/frontend/deploy/Dockerfile" -t "$IMG_FRONTEND" "$ROOT/frontend" >/dev/null
    fi
  fi
  [[ "$built" == "1" ]] && ok "应用镜像构建完成" || info "应用镜像已存在, 跳过构建 (加 --rebuild 强制重建)"
}

node_names() { kubectl get nodes -o jsonpath='{.items[*].metadata.name}'; }

# 判断节点是否为 kind 容器节点 (可 docker exec 进入, 用 ctr 管理镜像)
# kubeadm / docker-desktop 等节点非 docker 容器, 返回 1; 这类节点与宿主机共享镜像或由 kubelet 远程拉取
node_is_kind_container() {
  local node="$1"
  docker exec "$node" true >/dev/null 2>&1
}

image_in_node() {
  local node="$1" img="$2"
  # 非 kind 节点: 镜像由宿主机共享 (docker runtime) 或 kubelet 拉取, 视为已满足
  node_is_kind_container "$node" || return 0
  local refs; refs="$(docker exec "$node" ctr -n k8s.io images ls -q 2>/dev/null)"
  # 私有/带 registry 的镜像按原 tag 存储; docker hub 镜像存储为 docker.io/<tag>
  grep -Fxq "$img" <<<"$refs" && return 0
  grep -Fxq "docker.io/$img" <<<"$refs" && return 0
  return 1
}

load_images_to_nodes() {
  local all_images=("$IMG_PARADEDB" "$IMG_REDIS" "$IMG_MINIO" "$IMG_SPICEDB" "$IMG_OPA" \
                    "$IMG_API" "$IMG_WORKER" "$IMG_PROM" "$IMG_GRAFANA" "$IMG_TEMPO" "$IMG_OTEL")
  [[ "$WITH_UI" == "1" ]] && all_images+=("$IMG_PRODUCT_A" "$IMG_FRONTEND")
  local nodes; nodes="$(node_names)"
  local missing=()
  # --rebuild 重建过应用镜像后, kind 节点中同 tag 的旧镜像需先移除 (非 kind 节点无 ctr, 跳过)
  if [[ "$REBUILD" == "1" ]]; then
    local app_imgs=("$IMG_API" "$IMG_WORKER")
    [[ "$WITH_UI" == "1" ]] && app_imgs+=("$IMG_PRODUCT_A" "$IMG_FRONTEND")
    info "  --rebuild: 清除 kind 节点中旧的应用镜像以强制重新导入"
    for node in $nodes; do
      node_is_kind_container "$node" || continue
      for img in "${app_imgs[@]}"; do
        docker exec "$node" ctr -n k8s.io images rm "$img" "docker.io/$img" >/dev/null 2>&1 || true
      done
    done
  fi
  for img in "${all_images[@]}"; do
    if ! image_local_exists "$img"; then
      missing+=("$img"); continue
    fi
    for node in $nodes; do
      if ! node_is_kind_container "$node"; then
        # kubeadm / docker-desktop: 节点与宿主机共享镜像 (docker runtime) 或由 kubelet 拉取
        info "  $node (非 kind 节点) 跳过导入, 依赖本机共享/远程拉取: $img"
        continue
      fi
      if image_in_node "$node" "$img"; then
        info "  $node 已存在 $img, 跳过"
      else
        info "  导入 $img -> $node"
        docker save "$img" | docker exec -i "$node" ctr -n k8s.io images import - >/dev/null 2>&1 \
          || { warn "导入 $img 到 $node 失败, 部署时将尝试远程拉取"; }
      fi
    done
  done
  if (( ${#missing[@]} > 0 )); then
    warn "以下镜像本地不存在, 将尝试从远程拉取 (若失败请手动 docker pull):"
    printf '  - %s\n' "${missing[@]}"
  fi
}

render_manifests() {
  info "渲染 manifests 到 $RENDER_DIR"
  cp "$K8S_DIR"/*.yaml "$RENDER_DIR/"
  sed -i '' \
    -e "s#__IMAGE_PARADEDB__#$IMG_PARADEDB#g" \
    -e "s#__IMAGE_REDIS__#$IMG_REDIS#g" \
    -e "s#__IMAGE_MINIO__#$IMG_MINIO#g" \
    -e "s#__IMAGE_SPICEDB__#$IMG_SPICEDB#g" \
    -e "s#__IMAGE_OPA__#$IMG_OPA#g" \
    -e "s#__IMAGE_API__#$IMG_API#g" \
    -e "s#__IMAGE_WORKER__#$IMG_WORKER#g" \
    -e "s#__IMAGE_PROM__#$IMG_PROM#g" \
    -e "s#__IMAGE_GRAFANA__#$IMG_GRAFANA#g" \
    -e "s#__IMAGE_TEMPO__#$IMG_TEMPO#g" \
    -e "s#__IMAGE_OTEL__#$IMG_OTEL#g" \
    -e "s#__IMAGE_PRODUCT_A__#$IMG_PRODUCT_A#g" \
    -e "s#__IMAGE_FRONTEND__#$IMG_FRONTEND#g" \
    "$RENDER_DIR"/*.yaml 2>/dev/null || sed -i \
    -e "s#__IMAGE_PARADEDB__#$IMG_PARADEDB#g" \
    "$RENDER_DIR"/*.yaml
}

cm_apply() {
  # $1=name $2...=--from-file args  (用 kubectl create --dry-run | apply 实现幂等)
  local name="$1"; shift
  kubectl create configmap "$name" -n "$NS" "$@" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
}

apply_configmaps() {
  info "创建/更新 ConfigMaps (从仓库文件)"
  cm_apply pg-init-sql --from-file=init-postgres.sql="$ROOT/scripts/init-postgres.sql"
  cm_apply pg-bootstrap --from-file=paradedb-bootstrap.sh="$ROOT/scripts/paradedb-bootstrap.sh"
  cm_apply otel-config --from-file=otel-collector-config.yaml="$ROOT/deploy/observability/otel-collector-config.yaml"
  cm_apply prometheus-config \
    --from-file=prometheus.yml="$ROOT/deploy/observability/prometheus.yml" \
    --from-file=alerting-rules.yml="$ROOT/deploy/observability/alerting-rules.yml"
  cm_apply tempo-config --from-file=tempo.yaml="$ROOT/deploy/observability/tempo.yaml"
  cm_apply grafana-datasource --from-file=grafana-datasource.yml="$ROOT/deploy/observability/grafana-datasource.yml"
  cm_apply grafana-dashboards \
    --from-file=dashboards.yml="$ROOT/deploy/observability/grafana/dashboards.yml" \
    --from-file=agentportcore-runs.json="$ROOT/deploy/observability/grafana/agentportcore-runs.json"
  # 从 .env 导入 (清理注释/空行/引号), 作为基础配置, 由 shared configmap 覆盖连接地址
  local dotenv="$RENDER_DIR/.env.clean"
  # 清理注释/空行/引号, 并按 key 去重 (后者覆盖前者, 与 shell/env 文件语义一致)
  sed -E -e 's/^[[:space:]]*#.*$//' -e '/^[[:space:]]*$/d' -e 's/^[[:space:]]+//' \
         -e 's/="([^"]*)"$/=\1/' -e "s/='([^']*)'$/=\1/" "$ROOT/.env" \
    | awk -F= 'NF>=2 { key=$1; sub(/^[[:space:]]+/,"",key); sub(/[[:space:]]+$/,"",key); seen[key]=$0 }
               END { for (k in seen) print seen[k] }' > "$dotenv"
  cm_apply agentportcore-dotenv --from-env-file="$dotenv"
}

apply_file() { kubectl apply -n "$NS" -f "$RENDER_DIR/$1" >/dev/null; }

wait_deploy() {
  info "  等待 $1 就绪 ..."
  kubectl -n "$NS" rollout status deployment/"$1" --timeout=300s >/dev/null && ok "  $1 ready" || { err "$1 未就绪"; kubectl -n "$NS" describe pod -l app="$1" 2>/dev/null | tail -20; return 1; }
}

deploy_core() {
  info "=== 1/4 基础设施 ==="
  apply_file "00-namespace.yaml"
  apply_file "01-config.yaml"
  apply_file "postgres.yaml"; apply_file "redis.yaml"; apply_file "minio.yaml"; apply_file "opa.yaml"; apply_file "spicedb.yaml"
  wait_deploy postgres; wait_deploy redis; wait_deploy minio; wait_deploy opa; wait_deploy spicedb

  info "=== 2/4 鉴权服务 ==="
  apply_file "authz.yaml"; wait_deploy authz-service

  info "=== 3/4 数据库迁移 ==="
  kubectl -n "$NS" delete job migration-runner --ignore-not-found >/dev/null
  apply_file "migration.yaml"
  info "  等待迁移 Job 完成 ..."
  if kubectl -n "$NS" wait --for=condition=complete job/migration-runner --timeout=300s >/dev/null 2>&1; then
    ok "  migration-runner complete"
  else
    warn "  migration-runner 未在超时内完成, 查看日志:"
    kubectl -n "$NS" logs job/migration-runner --tail=30 || true
  fi

  info "=== 4/4 应用引擎 ==="
  apply_file "api.yaml"; apply_file "worker.yaml"
  wait_deploy api
  info "  等待 worker 启动 (无探针, 检查 Running)..."
  kubectl -n "$NS" wait --for=condition=ready pod -l app=worker --timeout=180s >/dev/null 2>&1 || warn "  worker 探针未就绪 (worker 无健康端口, 属正常, 以日志为准)"
  ok "  worker deployed"
}

deploy_observability() {
  info "=== 可观测性栈 ==="
  apply_file "observability.yaml"
  wait_deploy otel-collector; wait_deploy tempo; wait_deploy prometheus; wait_deploy grafana
}

deploy_ui() {
  info "=== UI 层 (product-a + frontend) ==="
  apply_file "product-a.yaml"; apply_file "frontend.yaml"
  wait_deploy product-a; wait_deploy frontend
}

print_endpoints() {
  echo
  ok "部署完成! 访问入口 (NodePort; 若本机无法直连请用 kubectl port-forward):"
  echo "  API 健康检查 : http://localhost:30050/health"
  echo "  API          : http://localhost:30050"
  echo "  Authz        : http://localhost:30052"
  echo "  MinIO 控制台 : http://localhost:30901  (agentportcore / agentportcore)"
  echo "  Grafana      : http://localhost:30030  (admin123 / admin123)"
  echo "  Prometheus   : http://localhost:30090"
  echo "  Tempo        : http://localhost:30084"
  echo "  OPA          : http://localhost:30081"
  echo "  SpiceDB      : http://localhost:30082  (token: spicedb-dev-key)"
  [[ "$WITH_UI" == "1" ]] && echo "  Frontend     : http://localhost:30080"
  echo
  echo "  若 NodePort 不可达, 执行端口转发:"
  echo "    kubectl -n $NS port-forward svc/agentportcore-api 5050:5050 &"
  echo "    kubectl -n $NS port-forward svc/grafana 3000:3000 &"
  echo "  查看状态: scripts/k8s-deploy.sh --status"
  echo "  卸载:     scripts/k8s-deploy.sh --down"
}

verify() {
  info "验证 API 健康检查 ..."
  local resp
  for i in $(seq 1 10); do
    resp="$(curl -fsS --max-time 5 http://localhost:30050/health 2>/dev/null || true)"
    [[ -n "$resp" ]] && { ok "API (NodePort 30050) /health -> $resp"; return 0; }
    sleep 3
  done
  warn "NodePort 30050 不可达 (mac+kind 常见), 改用端口转发验证 ..."
  kubectl -n "$NS" port-forward svc/agentportcore-api 15050:5050 >/dev/null 2>&1 &
  local pf=$!; sleep 3
  resp="$(curl -fsS --max-time 5 http://localhost:15050/health 2>/dev/null || true)"
  kill "$pf" 2>/dev/null || true
  [[ -n "$resp" ]] && { ok "API (port-forward 15050) /health -> $resp"; return 0; }
  err "API 健康检查失败, 请查看: kubectl -n $NS logs -l app=api"
  return 1
}

cmd_status() {
  kubectl -n "$NS" get deploy,svc,pods,pvc 2>/dev/null || { err "namespace $NS 不存在"; exit 1; }
}

cmd_down() {
  warn "删除 namespace $NS (含所有资源与 PVC 数据) ..."
  kubectl delete namespace "$NS" --ignore-not-found --wait=false
  ok "已触发删除, 稍后执行: kubectl get ns $NS 确认"
}

main() {
  preflight
  case "$CMD" in
    status) cmd_status; exit 0 ;;
    down)   cmd_down; exit 0 ;;
  esac
  build_app_images
  load_images_to_nodes
  render_manifests
  apply_file "00-namespace.yaml"
  apply_configmaps
  deploy_core
  deploy_observability
  [[ "$WITH_UI" == "1" ]] && deploy_ui || info "跳过 UI 层 (加 --with-ui 部署 product-a + frontend)"
  verify || true
  print_endpoints
}

main "$@"