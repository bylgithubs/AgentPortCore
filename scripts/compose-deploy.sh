#!/usr/bin/env bash
# AgentPortCore docker compose 一键部署脚本 (前端+后端+基础设施+可观测性)
# 与 scripts/k8s-deploy.sh 对称, 镜像地址/版本完全统一。
# 用法:
#   scripts/compose-deploy.sh              # 一键部署完整全栈
#   scripts/compose-deploy.sh --rebuild    # 强制重新构建应用镜像
#   scripts/compose-deploy.sh --status     # 查看部署状态
#   scripts/compose-deploy.sh --down       # 停止并移除容器 (保留数据卷)
#   scripts/compose-deploy.sh --down -v    # 停止并移除容器与数据卷 (清空数据)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

REBUILD=0
CMD=deploy
DOWN_VOLUMES=""
for arg in "$@"; do
  case "$arg" in
    --rebuild) REBUILD=1 ;;
    --status)  CMD=status ;;
    --down)    CMD=down ;;
    -v|--volumes) DOWN_VOLUMES="-v" ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
  esac
done

c_blue=$'\033[1;34m'; c_green=$'\033[1;32m'; c_yellow=$'\033[1;33m'; c_red=$'\033[1;31m'; c_off=$'\033[0m'
info()  { echo "${c_blue}[INFO]${c_off} $*"; }
ok()    { echo "${c_green}[OK]${c_off}   $*"; }
warn()  { echo "${c_yellow}[WARN]${c_off} $*"; }
err()   { echo "${c_red}[ERR]${c_off}  $*" >&2; }

need() { command -v "$1" >/dev/null 2>&1 || { err "缺少依赖: $1"; exit 1; }; }

preflight() {
  need docker
  docker compose version >/dev/null 2>&1 || { err "缺少 docker compose 插件"; exit 1; }
  info "部署模式: docker compose (单主机, 含前端+后端+基础设施+可观测性+Langfuse)"
}

image_local_exists() { docker image inspect "$1" >/dev/null 2>&1; }

build_base_images() {
  # agentportcore:slim 是 api/worker/authz/product-a 的公共基础镜像 (Dockerfile 中 FROM agentportcore:slim)
  if [[ "$REBUILD" == "1" ]] || ! image_local_exists agentportcore:slim; then
    info "构建基础镜像 agentportcore:slim ..."
    docker build -f "$ROOT/engine/Dockerfile.slim" -t agentportcore:slim "$ROOT" >/dev/null
    ok "基础镜像 agentportcore:slim 构建完成"
  else
    info "基础镜像 agentportcore:slim 已存在, 跳过 (加 --rebuild 强制重建)"
  fi
}

compose_up() {
  info "构建并启动全部服务 (docker compose up -d --build) ..."
  # code-eval-executor 的 Dockerfile 为 FROM agentportcore-agentportcore-api:latest,
  # 该镜像名是 compose 给 agentportcore-api 服务构建产出的默认名。compose 并行构建时
  # code-eval 会先于 api 完成解析, 导致找不到该镜像。故先单独构建 api, 再整体 up。
  info "  预构建 api 镜像 (供 code-eval-executor 依赖解析) ..."
  docker compose build agentportcore-api >/dev/null
  docker compose up -d --build
  ok "服务已启动"
}

wait_ready() {
  info "等待 API 就绪 ..."
  local i resp
  for i in $(seq 1 40); do
    resp="$(curl -fsS --max-time 3 http://localhost:5050/health 2>/dev/null || true)"
    [[ -n "$resp" ]] && { ok "API /health -> $resp"; return 0; }
    sleep 3
  done
  warn "API 多次探测未就绪, 请查看日志: docker compose logs agentportcore-api"
  return 1
}

cmd_status() {
  docker compose ps
}

cmd_down() {
  warn "停止并移除 compose 服务 ${DOWN_VOLUMES:+(含数据卷)} ..."
  # shellcheck disable=SC2086
  docker compose down $DOWN_VOLUMES --remove-orphans
  ok "已停止"
}

print_endpoints() {
  echo
  ok "部署完成! 访问入口 (docker compose 端口映射, 直接 localhost 访问):"
  echo "  产品 (Product A)   : http://localhost                (user123 / user123)"
  echo "  控制台 (AgentHex)  : http://localhost/admin/         (admin123 / admin123)"
  echo "  API 健康检查       : http://localhost:5050/health"
  echo "  API / Swagger      : http://localhost:5050/docs"
  echo "  Authz              : http://localhost:5052/healthz"
  echo "  Product-A 后端     : http://localhost:8080/health    (/docs Swagger)"
  echo "  MinIO 控制台       : http://localhost:9001           (agentportcore / agentportcore)"
  echo "  Grafana            : http://localhost:3000           (admin123 / admin123)"
  echo "  Prometheus         : http://localhost:9091"
  echo "  Tempo              : http://localhost:3200"
  echo "  OPA                : http://localhost:8181"
  echo "  SpiceDB            : http://localhost:8443           (token: spicedb-dev-key)"
  echo "  Langfuse           : http://localhost:3001           (admin123@qq.com / admin123@)"
  echo
  echo "  查看状态: scripts/compose-deploy.sh --status"
  echo "  查看日志: docker compose logs -f <service>"
  echo "  卸载    : scripts/compose-deploy.sh --down       (保留数据)"
  echo "           scripts/compose-deploy.sh --down -v    (清空数据卷)"
}

ensure_all_started() {
  # 兜底: compose up 在 service_healthy 依赖尚未满足时, 会把部分服务停在 Created,
  # 待前置服务健康后需再次 up -d 才能拉起 (如 frontend/grafana 依赖 api/product-a/prometheus healthy)。
  info "确保所有后置依赖服务完成启动 ..."
  local i remaining
  for i in $(seq 1 25); do
    docker compose up -d >/dev/null 2>&1
    remaining="$(docker compose ps -a --format '{{.Status}}' | grep -c '^Created' || true)"
    [[ "$remaining" == "0" ]] && { ok "全部服务已启动"; return 0; }
    sleep 3
  done
  warn "仍有服务停在 Created, 请查看: docker compose ps -a"
  return 1
}

main() {
  preflight
  case "$CMD" in
    status) cmd_status; exit 0 ;;
    down)   cmd_down; exit 0 ;;
  esac
  build_base_images
  compose_up
  wait_ready || true
  ensure_all_started || true
  if [[ "${SKIP_LANGFUSE_BOOTSTRAP:-0}" != "1" ]]; then
    info "初始化 Langfuse 全栏目数据（幂等；设 SKIP_LANGFUSE_BOOTSTRAP=1 可跳过）..."
    bash scripts/bootstrap-langfuse.sh || true
  fi
  print_endpoints
}

main "$@"