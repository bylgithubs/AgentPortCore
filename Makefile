# ═══════════════════════════════════════════════════════════════════════
#  AgentPortCore  —  本地开发 & 运维 Makefile
# ═══════════════════════════════════════════════════════════════════════
#
#  入口快速导航:
#    make init             一键初始化（backend + frontend + postgres + migrate）
#    make dev              一键全栈本地开发（authz + api + worker + frontend-gateway）
#    make compose-up       Docker Compose 一键部署全栈（自动构建 + 健康检查 + 兜底拉起）
#    make compose-down     Docker Compose 停止并移除容器（保留数据卷）
#    make k8s-up           K8s 一键部署核心引擎 + 可观测性（kubeadm / kind / docker-desktop 自适应）
#    make k8s-up-ui        K8s 一键部署（额外部署 product-a + frontend）
#    make k8s-rebuild      K8s 一键部署（强制重建镜像 + product-a + frontend）
#    make k8s-down         K8s 删除整个 namespace
#    make test             全量 pytest
#
#  一键部署脚本:
#    Docker Compose: scripts/compose-deploy.sh   K8s: scripts/k8s-deploy.sh
#
#  后端服务（本地开发端口）:
#    authz      port 5052  authz_service.app:create_app (uvicorn --factory, 引擎权限链路前置依赖)
#    api        port 5050  agentportcore.engine.server.main:app (uvicorn)
#    worker     port 5051  agentportcore.engine.worker.main (独立进程)
#    product-a  port 5060  agentportcore.apps.product_a.server.main:app
#
# ═══════════════════════════════════════════════════════════════════════

# ── 颜色 ──────────────────────────────────────────────────────────────
CYAN      := \033[36m
GREEN     := \033[32m
YELLOW    := \033[33m
RESET     := \033[0m

# ── 端口 ──────────────────────────────────────────────────────────────
API_PORT       := 5050
WORKER_PORT    := 5051
PRODUCTA_PORT  := 5060
AUTHZ_PORT     := 5052
FRONTEND_PORT  := 5180
PG_PORT        := 5432

# ── 工具 ──────────────────────────────────────────────────────────────
DOCKER   := docker
UV       := uv
UVICORN  := $(UV) run uvicorn
PYTHON   := $(UV) run python
ALEMBIC  := $(UV) run alembic
PNPM     := pnpm
PG_CONTAINER := agentportcore-postgres

# ── 默认目标 ─────────────────────────────────────────────────────────
.DEFAULT_GOAL := help
.PHONY: help init init-backend init-frontend \
  compose-up compose-down compose-down-v compose-status compose-rebuild \
  k8s-up k8s-up-ui k8s-rebuild k8s-down k8s-status \
  postgres-up postgres-down postgres-nuke migrate \
  backend-api backend-worker backend-producta backend-authz backend-all backend-kill stop \
  mcp-server-start mcp-server-start-http mcp-tools-list \
  frontend frontend-gateway frontend-build \
  run-authz run-api run-worker run-producta run-fe-producta run-fe-admin run-fe-productb run-fe-gateway \
  dev \
  dc-up dc-down dc-build dc-logs \
  dev-up dev-down dev-lite-up dev-lite-down dev-logs dev-logs-api dev-logs-worker dev-status dev-restart dev-db-shell dev-db-reset \
  lint lint-fix format check verify type-check test test-unit test-integration test-fusion cov \
  gate-pr gate-merge gate-stress eval-l1 eval-all eval-check eval-increment eval-regression eval-capacity eval-sync-datasets eval-sync-skills eval-ensure-views eval-bootstrap-langfuse \
  clean \
  docker-build docker-push \
  obs-up obs-down obs-logs \
  helm-lint helm-template helm-install helm-uninstall k8s-crds \
  db-setup db-reset \
  migration-new migration-up migration-down migration-head migration-check migration-downgrade-all \
  db-backup db-restore db-snapshot \
  load-test benchmark-cp benchmark-scheduler benchmark-sandbox \
  pre-commit-install pre-commit-run \
  chaos-test \
  openapi-gen openapi-check

# ── help ──────────────────────────────────────────────────────────────
help: ## 显示可用命令
	@echo ""
	@echo "  $(CYAN)AgentPortCore$(RESET) 可用命令:"
	@echo ""
	@grep -E '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  $(GREEN)%-22s$(RESET) %s\n", $$1, $$2}'
	@echo ""

# ═══════════════════════════════════════════════════════════════════════
#  一、初始化
# ═══════════════════════════════════════════════════════════════════════
init: init-backend init-frontend postgres-up migrate ## 一键完成全部环境初始化

init-backend: ## 安装所有 Python workspace 包
	@echo "$(CYAN)▶ uv sync --all-extras --all-groups$(RESET)"
	$(UV) sync --all-extras --all-groups

init-frontend: ## 安装前端依赖
	@echo "$(CYAN)▶ pnpm install$(RESET)"
	cd frontend && $(PNPM) install

# ═══════════════════════════════════════════════════════════════════════
#  二、一键部署（Docker Compose / K8s）
#  ───────────────────────────────────────────────────────────────────────
#  推荐入口：走 scripts/*-deploy.sh，自动构建公共基础镜像、健康检查、
#  兜底拉起后置依赖；K8s 脚本兼容 kubeadm / kind / docker-desktop 三种集群。
# ═══════════════════════════════════════════════════════════════════════
compose-up: ## Docker Compose 一键部署全栈（自动构建 slim + 健康检查 + 兜底拉起）
	bash scripts/compose-deploy.sh

compose-rebuild: ## Docker Compose 一键部署并强制重建应用镜像
	bash scripts/compose-deploy.sh --rebuild

compose-down: ## Docker Compose 停止并移除容器（保留数据卷）
	bash scripts/compose-deploy.sh --down

compose-down-v: ## Docker Compose 停止并清空数据卷
	bash scripts/compose-deploy.sh --down -v

compose-status: ## 查看 Docker Compose 部署状态
	bash scripts/compose-deploy.sh --status

k8s-up: ## K8s 一键部署核心引擎 + 可观测性（kubeadm / kind / docker-desktop 自适应）
	bash scripts/k8s-deploy.sh

k8s-up-ui: ## K8s 一键部署（额外部署 product-a + frontend）
	bash scripts/k8s-deploy.sh --with-ui

k8s-rebuild: ## K8s 一键部署（强制重建应用镜像 + product-a + frontend，代码变更后使用）
	bash scripts/k8s-deploy.sh --rebuild --with-ui

k8s-down: ## K8s 删除整个 namespace（含所有资源与 PVC 数据）
	bash scripts/k8s-deploy.sh --down

k8s-status: ## 查看 K8s 部署状态
	bash scripts/k8s-deploy.sh --status

# ═══════════════════════════════════════════════════════════════════════
#  三、Postgres (本地 docker，供本地开发直连)
# ═══════════════════════════════════════════════════════════════════════
postgres-up: ## 启动 Postgres docker 容器
	@if $(DOCKER) ps -a --format '{{.Names}}' | grep -q '^$(PG_CONTAINER)$$'; then \
		echo "$(YELLOW)▶ $(PG_CONTAINER) 已存在，启动中...$(RESET)"; \
		$(DOCKER) start $(PG_CONTAINER); \
	else \
		echo "$(CYAN)▶ 新建 Postgres 容器 $(PG_CONTAINER)$(RESET)"; \
		$(DOCKER) run -d --name $(PG_CONTAINER) \
			-e POSTGRES_USER=agentportcore \
			-e POSTGRES_PASSWORD=agentportcore \
			-e POSTGRES_DB=agentportcore \
			-p $(PG_PORT):5432 \
			-v agentportcore-pgdata:/var/lib/postgresql/data \
			-v $(CURDIR)/scripts/init-postgres.sql:/docker-entrypoint-initdb.d/1-init.sql:ro \
			paradedb/paradedb:pg18; \
	fi
	@echo "$(GREEN)✔ Postgres -> localhost:$(PG_PORT)$(RESET)"

postgres-down: ## 停止 Postgres 容器 (保留数据)
	-@$(DOCKER) stop $(PG_CONTAINER) 2>/dev/null || true
	@echo "$(GREEN)✔ Postgres 已停止$(RESET)"

postgres-nuke: ## 删除 Postgres 容器及数据卷
	-@$(DOCKER) rm -f $(PG_CONTAINER) 2>/dev/null || true
	@echo "$(YELLOW)✔ Postgres 容器及数据已清理$(RESET)"

migrate: ## 运行 Alembic 数据库迁移
	@echo "$(CYAN)▶ alembic upgrade head$(RESET)"
	$(ALEMBIC) upgrade head --config alembic.ini
	@echo "$(GREEN)✔ 迁移完成$(RESET)"

# ═══════════════════════════════════════════════════════════════════════
#  四、后端服务（本地开发进程）
# ═══════════════════════════════════════════════════════════════════════
backend-api: ## Engine API (port $(API_PORT))
	$(UVICORN) agentportcore.engine.server.main:app \
		--host 0.0.0.0 --port $(API_PORT) --reload

backend-worker: ## Engine 分布式 Worker (独立进程, port $(WORKER_PORT))
	DATABASE_URL="postgresql+asyncpg://agentportcore:agentportcore@localhost:5432/agentportcore" \
	$(PYTHON) -m agentportcore.engine.worker.main

backend-producta: ## Product A BFF (port $(PRODUCTA_PORT))
	$(UVICORN) agentportcore.apps.product_a.server.main:app \
		--host 0.0.0.0 --port $(PRODUCTA_PORT) --reload

backend-authz: ## authz-service 独立授权服务 (port $(AUTHZ_PORT), SpiceDB + OPA)
	$(UVICORN) authz_service.app:create_app \
		--factory --host 0.0.0.0 --port $(AUTHZ_PORT) --reload

backend-all: ## 后台并行启动 authz-service + api + worker + producta
	@echo "$(CYAN)▶ 后台启动 authz-service ...$(RESET)"
	@$(UVICORN) authz_service.app:create_app --factory \
		--host 0.0.0.0 --port $(AUTHZ_PORT) --reload >/tmp/agentport-authz.log 2>&1 &
	@echo "$(CYAN)▶ 等待 authz-service 健康 (SpiceDB schema + OPA policy + PG 全量同步, 最多 60s) ...$(RESET)"
	@for i in $$(seq 1 60); do \
		if curl -sf http://localhost:$(AUTHZ_PORT)/healthz >/dev/null 2>&1; then \
			echo "$(GREEN)  ✔ authz-service ready (took $${i}s)$(RESET)"; break; fi; \
		sleep 1; \
	done
	@echo "$(CYAN)▶ 后台启动 Engine API ...$(RESET)"
	@$(UVICORN) agentportcore.engine.server.main:app \
		--host 0.0.0.0 --port $(API_PORT) --reload >/tmp/agentport-api.log 2>&1 &
	@echo "$(CYAN)▶ 后台启动 Engine Worker ...$(RESET)"
	@DATABASE_URL="postgresql+asyncpg://agentportcore:agentportcore@localhost:5432/agentportcore" \
		$(PYTHON) -m agentportcore.engine.worker.main >/tmp/agentport-worker.log 2>&1 &
	@echo "$(CYAN)▶ 后台启动 Product A ...$(RESET)"
	@$(UVICORN) agentportcore.apps.product_a.server.main:app \
		--host 0.0.0.0 --port $(PRODUCTA_PORT) --reload >/tmp/agentport-producta.log 2>&1 &
	@echo "$(GREEN)✔ 后端 4 进程已后台启动 (authz-service 已就绪)$(RESET)"
	@echo "   authz       -> http://localhost:$(AUTHZ_PORT)/healthz   (log /tmp/agentport-authz.log)"
	@echo "   api         -> http://localhost:$(API_PORT)/docs        (log /tmp/agentport-api.log)"
	@echo "   worker      -> http://localhost:$(WORKER_PORT)/health   (log /tmp/agentport-worker.log)"
	@echo "   product-a   -> http://localhost:$(PRODUCTA_PORT)/health (log /tmp/agentport-producta.log)"

backend-kill: ## 停止所有后端进程
	-@pkill -f "authz_service.app" 2>/dev/null || true
	-@pkill -f "uvicorn.*agentportcore" 2>/dev/null || true
	-@pkill -f "agentportcore.engine.worker" 2>/dev/null || true
	-@pkill -f "agentportcore.mcp_ecosystem" 2>/dev/null || true
	@echo "$(GREEN)✔ 所有后端进程已终止$(RESET)"

stop: backend-kill ## 停止后端 + 前端（vite/node/concurrently）
	-@pkill -f "vite" 2>/dev/null || true
	-@pkill -f "concurrently" 2>/dev/null || true
	-@for port in $(API_PORT) $(WORKER_PORT) $(AUTHZ_PORT) $(PRODUCTA_PORT) $(FRONTEND_PORT) 5173 5174 5181 5175 5176; do \
		pids=$$(lsof -ti :$$port 2>/dev/null); \
		if [ -n "$$pids" ]; then kill -9 $$pids 2>/dev/null || true; fi; \
	done
	@echo "$(GREEN)✔ 前后端所有进程已终止$(RESET)"

mcp-server-start: ## 启动 Layer5 MCP 外置服务 (stdio, 默认)
	$(PYTHON) -m agentportcore.mcp_ecosystem.server

mcp-server-start-http: ## 启动 Layer5 MCP 外置服务 (streamable HTTP, port 8765)
	MCP_TRANSPORT=streamable_http $(PYTHON) -m agentportcore.mcp_ecosystem.server

mcp-tools-list: ## 列出 MCP 已注册工具
	$(PYTHON) -c "from agentportcore.mcp_ecosystem import get_multimodal_tools; tools = get_multimodal_tools(); print('Layer5 MCP Ecosystem Tools:'); [print(f'  {t[\"name\"]:20s} - {t[\"description\"]}') for t in tools]"

# ═══════════════════════════════════════════════════════════════════════
#  五、前端
#  ───────────────────────────────────────────────────────────────────────
#  动态变量方式（backend-* / frontend-*）与下方静态 run-* 并存，互不影响。
#  run-* 全部写死端口与 module:app，可直接复制到终端或 IDE Run Configuration：
#    后端:
#      uvicorn authz_service.main:app                       --host 0.0.0.0 --port 5052 --reload
#      uvicorn agentportcore.engine.server.main:app         --host 0.0.0.0 --port 5050 --reload
#      uvicorn agentportcore.engine.worker.main:app         --host 0.0.0.0 --port 5051 --reload
#      uvicorn agentportcore.apps.product_a.server.main:app --host 0.0.0.0 --port 5060 --reload
#    前端 (端口固定在各 vite.config.ts):
#      pnpm --filter product-a dev          # 5173
#      pnpm --filter admin-console dev      # 5174
#      pnpm --filter product-b dev          # 5175
#      pnpm exec vite --config dev-gateway.vite.config.ts   # 5180
# ═══════════════════════════════════════════════════════════════════════
frontend: ## 同时启动 product-a + admin-console (双端口)
	cd frontend && $(PNPM) dev

frontend-gateway: ## 前端合并网关 (单入口 port $(FRONTEND_PORT))
	cd frontend && $(PNPM) dev:gateway

frontend-build: ## 构建所有前端
	cd frontend && $(PNPM) build

run-authz: ## [静态] authz-service 固定端口 5052 (module:app 形式)
	$(UVICORN) authz_service.main:app --host 0.0.0.0 --port 5052 --reload

run-api: ## [静态] Engine API 固定端口 5050
	$(UVICORN) agentportcore.engine.server.main:app --host 0.0.0.0 --port 5050 --reload

run-worker: ## [静态] Engine Worker 固定端口 5051
	DATABASE_URL="postgresql+asyncpg://agentportcore:agentportcore@localhost:5432/agentportcore" \
	$(UVICORN) agentportcore.engine.worker.main:app --host 0.0.0.0 --port 5051 --reload

run-producta: ## [静态] Product A BFF 固定端口 5060
	$(UVICORN) agentportcore.apps.product_a.server.main:app --host 0.0.0.0 --port 5060 --reload

run-fe-producta: ## [静态] product-a 前端 固定端口 5173
	cd frontend && $(PNPM) --filter product-a dev

run-fe-admin: ## [静态] admin-console 前端 固定端口 5174
	cd frontend && $(PNPM) --filter admin-console dev

run-fe-productb: ## [静态] product-b 前端 固定端口 5175
	cd frontend && $(PNPM) --filter product-b dev

run-fe-gateway: ## [静态] 前端合并网关 固定端口 5180
	cd frontend && $(PNPM) dev:gateway

# ═══════════════════════════════════════════════════════════════════════
#  六、一键开发
# ═══════════════════════════════════════════════════════════════════════
dev: backend-all frontend-gateway ## 一键全栈: 后端 4 进程 (含 authz-service) + 前端网关
	@echo ""
	@echo "$(GREEN)══════════════════════════════════════════════$(RESET)"
	@echo "$(GREEN)  AgentPortCore 本地开发环境已启动$(RESET)"
	@echo "$(GREEN)══════════════════════════════════════════════$(RESET)"
	@echo "  前端 (单入口)  -> http://localhost:$(FRONTEND_PORT)"
	@echo "  authz-service  -> http://localhost:$(AUTHZ_PORT)/healthz"
	@echo "  Engine API     -> http://localhost:$(API_PORT)/docs"
	@echo "  Engine Worker  -> http://localhost:$(WORKER_PORT)"
	@echo "  Product A      -> http://localhost:$(PRODUCTA_PORT)/health"
	@echo "$(YELLOW)  Ctrl+C 停后端；前端网关需单独 Ctrl+C$(RESET)"

# ═══════════════════════════════════════════════════════════════════════
#  七、Docker Compose 运维
#  ───────────────────────────────────────────────────────────────────────
#  三层粒度，按需选用：
#    make compose-up  : 推荐一键部署（脚本，自动构建 slim + 健康检查 + 兜底拉起）→ 见第二节
#    make dc-up/build : 裸 docker compose 命令快捷（底层，不做健康检查）
#    make dev-up/...  : 便捷运维（带 banner / status / logs / restart / db-shell）
# ═══════════════════════════════════════════════════════════════════════
dc-up: ## docker compose up -d 全栈（不构建，要求镜像已存在）
	docker compose up -d

dc-build: ## docker compose up -d --build（构建并启动）
	docker compose up -d --build

dc-down: ## docker compose down
	docker compose down

dc-logs: ## docker compose logs -f
	docker compose logs -f

dev-up: ## Full stack docker compose (API + Worker + Postgres + Grafana + Tempo)
	docker compose up -d --build
	@echo ""
	@echo "  ┌─────────────────────────────────────┐"
	@echo "  │ AgentPortCore dev stack is UP!      │"
	@echo "  ├─────────────────────────────────────┤"
	@echo "  │  API:       http://localhost:5050   │"
	@echo "  │  Worker:    http://localhost:5051   │"
	@echo "  │  Grafana:   http://localhost:3000   │"
	@echo "  │  Tempo:     http://localhost:3200   │"
	@echo "  │  Prometheus:http://localhost:9090   │"
	@echo "  │  AlertMgr:  http://localhost:9093   │"
	@echo "  └─────────────────────────────────────┘"

dev-down: ## Full stack docker compose down
	docker compose down --remove-orphans

dev-lite-up: ## Lite stack (just Postgres + API + Worker, no obs)
	docker compose -f docker-compose.dev.yml up -d --build

dev-lite-down:
	docker compose -f docker-compose.dev.yml down --remove-orphans

dev-logs: ## Tail all container logs
	docker compose logs -f --tail=100

dev-logs-api:
	docker compose logs -f agentportcore-api --tail=100

dev-logs-worker:
	docker compose logs -f agentportcore-worker --tail=100

dev-status: ## ps + health check summary
	docker compose ps
	@echo ""
	@echo "Health checks:"
	-curl -sf http://localhost:5050/health && echo "  API:   ✅ UP" || echo "  API:   ❌ DOWN"
	-curl -sf http://localhost:5051/health && echo "  Worker:✅ UP" || echo "  Worker:❌ DOWN"
	-curl -sf http://localhost:3000/api/health && echo "  Grafana:✅ UP" || echo "  Grafana:❌ DOWN"

dev-restart: ## Restart API + Worker (keeps Postgres + Grafana)
	docker compose restart agentportcore-api agentportcore-worker

dev-db-shell: ## Postgres interactive shell
	docker compose exec postgres psql -U agentportcore -d agentportcore

dev-db-reset: ## ⚠️  Reset DB (volume wipe)
	docker compose down -v && docker compose up -d postgres
	@echo "DB wiped. Run 'make migration-up' or 'make dev-up' to re-init."

# ═══════════════════════════════════════════════════════════════════════
#  八、质量 & 测试（Lint / Format / Type / Test / 评测门禁）
# ═══════════════════════════════════════════════════════════════════════
lint: ## Ruff 代码检查
	uv run ruff check .

lint-fix: ## Ruff 自动修复 + 格式化
	uv run ruff check --fix . && uv run ruff format .

format: ## Ruff 格式化
	uv run ruff format .

check: ## Ruff check + format --check (CI gate)
	uv run ruff check . && uv run ruff format --check . && echo "ALL GOOD"

verify: check test ## 预提交全量验证 (ruff + pytest)

type-check: ## 前后端类型检查
	cd frontend && $(PNPM) type-check

test: ## pytest 全量测试
	uv run pytest tests -v

test-unit: ## 只跑 unit 标记
	uv run pytest tests -v -m unit

test-integration: ## 只跑 integration 标记
	uv run pytest tests -v -m integration

test-fusion: ## 只跑融合方案相关测试 (fusion_*)
	uv run pytest tests/unit/test_fusion_*.py -v --tb=short

cov: ## 生成 engine 覆盖率报告（输出 engine/coverage.xml）
	cd engine && uv run --with pytest-cov pytest tests/unit tests/integration/test_routers_db.py --cov=agentportcore --cov-report=term-missing --cov-report=xml:coverage.xml -q

# ── 四层防护评测体系 (eval/) ─────────────────────────────────────────────
# 门禁入口统一走 eval/scripts/run_experiment.py：离线 L1 硬门禁 + v4 统一测量
# + 本地决策 + 降级逃生。阈值/规则单一事实来源：eval/gate_config.yaml
gate-pr: ## PR 阻塞门禁：离线 L1 硬门禁（零外部依赖，<=60s），失败即 exit 1
	uv run python eval/scripts/run_experiment.py --only-l1 --dataset pr

gate-merge: ## merge 全量门禁：L1 硬门禁 + v4 统一测量 + L2/L3 阈值决策（平台不可用默认 fail-closed）
	uv run python eval/scripts/run_experiment.py --dataset merge

gate-stress: ## 定时压测门禁：全量数据集回归（平台不可用时加 --allow-platform-degraded 逃生）
	uv run python eval/scripts/run_experiment.py --dataset stress

# 兼容旧命令名：实质走新体系，避免新旧双轨
eval-l1: gate-pr ## [兼容] 同 gate-pr
eval-all: gate-merge ## [兼容] 同 gate-merge

eval-check: ## 评测集终态验收校验（数量/覆盖/复现/默认全绿）— 数据集质量，独立于门禁
	uv run python eval/scripts/verify_dataset.py

eval-increment: ## L2 每周增量样本生成（按 ISO 周确定性新增，幂等可重入）
	uv run python eval/scripts/increment_l2.py

eval-regression: ## 版本回归对比守门（参考不阻塞）— 阶段2 由 v4 baseline 对比替代
	uv run python eval/scripts/regression_gate.py

eval-capacity: ## locust 容量压测门禁（SUT 不可达时优雅跳过）
	uv run python eval/scripts/capacity_gate.py

eval-sync-datasets: ## 同步本地评测数据集（eval/datasets）到 Langfuse Datasets 栏目（幂等可重入）
	uv run python eval/scripts/sync_datasets_to_langfuse.py

eval-sync-skills: ## 同步项目 Agent 能力定义到 Langfuse Skills 栏目（幂等可重入）
	uv run python eval/scripts/sync_skills_to_langfuse.py

eval-ensure-views: ## 幂等创建 Langfuse ClickHouse default.traces 视图（修复 UI Scores 栏目 500）
	uv run python eval/scripts/ensure_langfuse_clickhouse_views.py

eval-bootstrap-langfuse: ## 一键初始化 Langfuse 全栏目数据（init key + 修复视图 + 同步 prompts/evaluators/skills/datasets/annotation + bootstrap experiment；幂等，compose-up 已自动调用）
	bash scripts/bootstrap-langfuse.sh

# ═══════════════════════════════════════════════════════════════════════
#  九、Docker 镜像构建
# ═══════════════════════════════════════════════════════════════════════
docker-build: ## Build API + Worker images (多阶段 uv sync)
	docker build -f engine/Dockerfile.api -t agentportcore/api:local .
	docker build -f engine/Dockerfile.worker -t agentportcore/worker:local .

docker-push: ## Push 到 registry (需先 docker login)
	docker push $(DOCKER_REGISTRY:-registry.local)/agentportcore/api:latest
	docker push $(DOCKER_REGISTRY:-registry.local)/agentportcore/worker:latest

# ═══════════════════════════════════════════════════════════════════════
#  十、Observability 栈
# ═══════════════════════════════════════════════════════════════════════
obs-up: ## 启动 Prometheus + Grafana + Tempo + OTel Collector
	cd deploy/observability && docker compose up -d

obs-down: ## 关闭 observability 栈
	cd deploy/observability && docker compose down

obs-logs: ## 查看 observability 日志
	cd deploy/observability && docker compose logs -f

# ═══════════════════════════════════════════════════════════════════════
#  十一、Helm / K8s 运维
# ═══════════════════════════════════════════════════════════════════════
helm-lint: ## Helm Chart lint 验证
	helm lint deploy/helm/agentportcore --set database.password=lint_secret

helm-template: ## Helm Chart 渲染 (dry-run)
	helm template agentportcore deploy/helm/agentportcore --set database.password=dev_password | head -80

helm-install: postgres-up migrate ## Helm install (本地 minikube/kind)
	helm install agentportcore deploy/helm/agentportcore \
		--namespace agentportcore --create-namespace \
		--set database.host=host.docker.internal \
		--set database.password=agentportcore \
		--set api.replicaCount=1 --set worker.replicaCount=1

helm-uninstall: ## Helm uninstall
	helm uninstall agentportcore -n agentportcore 2>/dev/null || true

k8s-crds: ## Apply AgentPortCore CRDs
	kubectl apply -f deploy/k8s/crds/

# ═══════════════════════════════════════════════════════════════════════
#  十二、数据库运维 (本地 psql)
# ═══════════════════════════════════════════════════════════════════════
db-setup: ## 本地 psql 创建数据库 + ParadeDB 扩展
	@echo "$(CYAN)▶ psql: create database agentportcore + ParadeDB extensions (vector / pg_search / pg_trgm)$(RESET)"
	-@psql -c "SELECT 1 FROM pg_database WHERE datname='agentportcore'" | grep -q 1 2>/dev/null || \
		psql -c "CREATE DATABASE agentportcore;" 2>/dev/null || true
	@psql -d agentportcore -c "CREATE EXTENSION IF NOT EXISTS vector;" 2>/dev/null || true
	@psql -d agentportcore -c "CREATE EXTENSION IF NOT EXISTS pg_search;" 2>/dev/null || true
	@psql -d agentportcore -c "CREATE EXTENSION IF NOT EXISTS pg_trgm;" 2>/dev/null || \
		echo "$(YELLOW)  未检测到 pg_trgm (普通 Postgres 也自带)，跳过$(RESET)"
	@echo "$(GREEN)✔ db-setup 完成（ParadeDB pg18 推荐容器启动后自动初始化）$(RESET)"

db-reset: postgres-nuke postgres-up migrate ## 一键重置 Postgres + 重新迁移
	@echo "$(GREEN)✔ db-reset 完成 (容器重建 + alembic upgrade head)$(RESET)"

# ═══════════════════════════════════════════════════════════════════════
#  十三、DB Migrations (Alembic)
# ═══════════════════════════════════════════════════════════════════════
migration-new: ## Create new migration revision (usage: make migration-new MSG="add foobar table")
	cd engine/src/agentportcore/engine/infrastructure/postgres/migrations && alembic revision --autogenerate -m "$(MSG)"

migration-up: ## Apply all pending migrations to head
	uv run python -c "import asyncio; from agentportcore.engine.infrastructure.postgres.database import Database; asyncio.run(Database.run_migrations_up())"

migration-down: ## Rollback one migration
	uv run python -c "import asyncio; from agentportcore.engine.infrastructure.postgres.database import Database; asyncio.run(Database.run_migrations_down())"

migration-head: ## Show current migration version
	uv run python -c "import asyncio; from agentportcore.engine.infrastructure.postgres.database import Database; asyncio.run(Database.show_migration_head())"

migration-check: ## CI: verify no empty pass-only migrations exist
	uv run python scripts/check_migrations.py

migration-downgrade-all: ## Reset DB (all migrations down)
	cd engine/src/agentportcore/engine/infrastructure/postgres/migrations && alembic downgrade base

# ═══════════════════════════════════════════════════════════════════════
#  十四、Postgres Backup / Restore
# ═══════════════════════════════════════════════════════════════════════
db-backup: ## pg_dump (docker) → backups/agentportcore-YYYYMMDD-HHMMSS.sql
	@mkdir -p backups
	docker compose exec -T postgres pg_dump -U agentportcore agentportcore > backups/agentportcore-$$(date +%Y%m%d-%H%M%S).sql
	@echo "Backup saved to backups/"

db-restore: ## pg_restore from backups/<file>.sql
	@if [ -z "$(BACKUP_FILE)" ]; then echo "Usage: make db-restore BACKUP_FILE=backups/xxx.sql"; exit 1; fi
	docker compose exec -T postgres psql -U agentportcore -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
	cat $(BACKUP_FILE) | docker compose exec -T postgres psql -U agentportcore -d agentportcore
	@echo "Restored from $(BACKUP_FILE)"

db-snapshot: ## pg_dump custom format (compressed, parallel)
	@mkdir -p backups
	docker compose exec -T postgres pg_dump -U agentportcore -Fc -f /tmp/agentportcore.backup agentportcore
	docker compose cp postgres:/tmp/agentportcore.backup backups/agentportcore-$$(date +%Y%m%d-%H%M%S).backup
	@echo "Custom-format snapshot saved to backups/"

# ═══════════════════════════════════════════════════════════════════════
#  十五、Benchmarks / Load Test
# ═══════════════════════════════════════════════════════════════════════
load-test: benchmark-cp benchmark-scheduler benchmark-sandbox ## 全量性能基准测试汇总

benchmark-cp: ## Delta Checkpoint 压缩率基准
	@echo "$(CYAN)▶ checkpoint_delta_bench$(RESET)"
	uv run python tests/benchmarks/checkpoint_delta_bench.py

benchmark-scheduler: ## Scheduler 调度吞吐量基准
	@echo "$(CYAN)▶ scheduler_bench$(RESET)"
	uv run python tests/benchmarks/scheduler_bench.py

benchmark-sandbox: ## Sandbox 并发压力测试
	@echo "$(CYAN)▶ sandbox_stress_test$(RESET)"
	uv run python tests/benchmarks/sandbox_stress_test.py

# ═══════════════════════════════════════════════════════════════════════
#  十六、Pre-commit
# ═══════════════════════════════════════════════════════════════════════
pre-commit-install: ## Install pre-commit hooks
	pip install pre-commit --quiet
	pre-commit install

pre-commit-run: ## Run pre-commit hooks on all files
	pre-commit run --all-files

# ═══════════════════════════════════════════════════════════════════════
#  十七、Chaos / Failover
# ═══════════════════════════════════════════════════════════════════════
chaos-test: ## Run CAS lease failover + worker crash simulation tests
	uv run pytest tests/integration/ -k "failover or chaos or lease" -v --tb=short

# ═══════════════════════════════════════════════════════════════════════
#  十八、OpenAPI
# ═══════════════════════════════════════════════════════════════════════
openapi-gen: ## 从 FastAPI 自动生成 OpenAPI spec 到 docs/openapi.json
	uv run python scripts/generate_openapi.py

openapi-check: ## CI 校验 OpenAPI spec 是否变更
	uv run python scripts/generate_openapi.py --check

# ═══════════════════════════════════════════════════════════════════════
#  十九、清理
# ═══════════════════════════════════════════════════════════════════════
clean: backend-kill ## 清理临时文件、缓存、进程
	-@find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	-@find . -type d -name .pytest_cache -exec rm -rf {} + 2>/dev/null || true
	-@find . -type d -name .ruff_cache -exec rm -rf {} + 2>/dev/null || true
	-@find frontend -type d -name .vite -exec rm -rf {} + 2>/dev/null || true
	@echo "$(GREEN)✔ 清理完成$(RESET)"