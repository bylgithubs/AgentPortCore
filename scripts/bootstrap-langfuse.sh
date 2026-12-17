#!/usr/bin/env bash
# Langfuse 一键部署后自动初始化（幂等 / best-effort / 不阻断部署）
#
# 背景（有依据）：Langfuse v4 UI 各栏目数据来源不同，部分需主动初始化，
# 否则重部署后栏目恒空：
#   - Tracing / Scores  : 来自业务/评测流量（OTel → langfuse），无需初始化，
#                         但需 ensure_langfuse_clickhouse_views 修复 v4 视图避免 Scores 500
#   - Prompts / Evaluators : 由 eval/scripts/sync.py push 从 Git 单向同步
#   - Skills            : 由 eval/scripts/sync_skills_to_langfuse.py 同步
#   - Datasets          : 由 eval/scripts/sync_datasets_to_langfuse.py 上传
#   - Human annotation  : 由 eval/scripts/ensure_annotation_queues.py 建队并绑定维度
#   - Experiments       : 由 eval/scripts/bootstrap_experiment.py 跑 L1 规则测量
#                         （无 LLM 依赖）产生首条 experiment run
#
# 幂等：所有脚本均为幂等实现；experiment 仅在尚无数据时跑，避免重复生成。
# 安全：任一步失败仅 warn，不阻断 compose-deploy 主流程。
#
# 用法（通常由 compose-deploy.sh 自动调用，也可手动重跑）：
#   scripts/bootstrap-langfuse.sh
#   BOOTSTRAP_EXPERIMENT_SAMPLES=50 scripts/bootstrap-langfuse.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

c_blue=$'\033[1;34m'; c_green=$'\033[1;32m'; c_yellow=$'\033[1;33m'; c_off=$'\033[0m'
binfo() { echo "${c_blue}[bootstrap]${c_off} $*"; }
bok()   { echo "${c_green}[bootstrap]${c_off} $*"; }
bwarn() { echo "${c_yellow}[bootstrap]${c_off} $*"; }

# ── 0. 前置检查：uv 可用才能跑 python 同步脚本 ──────────────────────────────
if ! command -v uv >/dev/null 2>&1; then
  bwarn "未安装 uv，跳过 langfuse 数据初始化（需手动执行各 eval/scripts 同步脚本）"
  exit 0
fi

LANGFUSE_URL="${LANGFUSE_BASE_URL:-http://localhost:3001}"

# ── 1. 等待 langfuse-web 就绪（init-langfuse 内部也会等，多一层保险） ────────
binfo "等待 Langfuse 就绪 (${LANGFUSE_URL}) ..."
for i in $(seq 1 60); do
  if curl -fsS "${LANGFUSE_URL}/api/public/health" >/dev/null 2>&1; then
    bok "Langfuse 就绪"
    break
  fi
  sleep 2
  if [ "$i" = "60" ]; then
    bwarn "Langfuse 120s 内未就绪，仍尝试继续（后续脚本会各自处理不可达）"
  fi
done

run_py() {
  # $1 = 相对脚本路径；其余为参数。统一日志前缀，失败不退出
  script="$1"; shift
  binfo "执行: uv run python ${script} $*"
  if uv run python "${script}" "$@"; then
    bok "完成: ${script}"
  else
    bwarn "失败（已忽略，不阻断部署）: ${script}"
  fi
}

# ── 2. init-langfuse：幂等创建 org/project/key 并写回 .env ───────────────────
# 检测 key 是否变化：变化说明是全新部署（或旧 key 失效），需重启 api/worker/collector
KEY_BEFORE="$(grep -E '^LANGFUSE_SECRET_KEY=' .env 2>/dev/null || true)"
run_py scripts/init-langfuse.py
KEY_AFTER="$(grep -E '^LANGFUSE_SECRET_KEY=' .env 2>/dev/null || true)"

if [ -n "${KEY_AFTER:-}" ] && [ "${KEY_BEFORE}" != "${KEY_AFTER}" ]; then
  binfo "检测到 Langfuse key 已（重）生成，重启 agentportcore-api / worker / otel-collector 加载新 key"
  docker compose restart agentportcore-api agentportcore-worker otel-collector >/dev/null 2>&1 || true
  sleep 12
  bok "相关服务已重启"
fi

# ── 3. 修复 v4 ClickHouse 视图（Scores 栏目 500 的根因） ─────────────────────
run_py eval/scripts/ensure_langfuse_clickhouse_views.py

# ── 4. 资源同步（Git → Langfuse，幂等） ──────────────────────────────────────
run_py eval/scripts/sync.py push
run_py eval/scripts/sync_skills_to_langfuse.py
run_py eval/scripts/sync_datasets_to_langfuse.py
run_py eval/scripts/ensure_annotation_queues.py

# ── 5. Bootstrap experiment：仅当尚无 experiment 分数时跑（避免重复） ───────
HAS_EXP="0"
_exp_out="$(docker exec langfuse-clickhouse clickhouse-client --query "SELECT count() FROM default.scores WHERE name='l1_deterministic'" 2>/dev/null)" || _exp_out="0"
HAS_EXP="$(printf '%s' "${_exp_out:-0}" | tr -cd '0-9')"
[ -z "${HAS_EXP}" ] && HAS_EXP="0"
if [ "${HAS_EXP}" -gt 0 ]; then
  binfo "已存在 experiment 分数（l1_deterministic=${HAS_EXP}），跳过重复 bootstrap experiment"
else
  binfo "尚无 experiment 数据，运行 bootstrap experiment（仅 L1 规则评测，无 LLM 依赖）"
  BOOTSTRAP_EXPERIMENT_SAMPLES="${BOOTSTRAP_EXPERIMENT_SAMPLES:-100}" run_py eval/scripts/bootstrap_experiment.py
fi

bok "Langfuse 全栏目数据初始化流程结束（Tracing/Sessions/Users/Models 随真实业务流量自动填充）"
exit 0