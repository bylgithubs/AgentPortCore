# ═══════════════════════════════════════════════════════════════════════
#  AgentMesh Makefile — 全栈开发 & 运维一键命令
# ═══════════════════════════════════════════════════════════════════════
#
#  项目架构
#  ───────────────────────────────────────────────────────────────
#  前端:
#    frontend/apps/product-a       -> 面向用户的聊天界面 (base: /)
#    frontend/apps/admin-console    -> 管理控制台          (base: /admin/)
#    frontend/apps/product-b       -> 预留产品 B
#    frontend/deploy/nginx.conf    -> 生产环境单入口路径分发
#
#  后端 (FastAPI + uvicorn):
#    LangGraph PG API      port 8001  agentmesh.engines.langgraph_pg.server.main:app
#    LangGraph PG Worker   port 8002  agentmesh.engines.langgraph_pg.worker.main:app
#    DeepAgents Engine     port 8003  agentmesh.engines.deepagents.server.main:app
#    Product A BFF         port 8080  agentmesh.apps.product_a.server.main:app
#
#  数据库:  PostgreSQL 16  (docker, 本地已有可跳过 postgres-up)
#  后端 workspace 结构 (uv workspace):
#    contracts/              # agentmesh-contracts (共享数据模型 / 协议)
#    shared/                 # agentmesh-shared    (共享工具 / 观测 / 配置)
#    engines/langgraph_pg/   # agentmesh-engines-langgraph-pg
#    engines/deepagents/     # agentmesh-engines-deepagents
#    apps/product_a/         # agentmesh-apps-product-a
#
#  依赖工具:
#    Python >= 3.13    https://www.python.org/
#    uv                https://docs.astral.sh/uv/
#    pnpm              https://pnpm.io/
#    Docker            https://www.docker.com/    (仅用于 Postgres 容器)
#
# ═══════════════════════════════════════════════════════════════════════
#
#  端口速查表
#  ───────────────────────────────────────────────────────────────
#    进程                 端口    访问地址 / Health
#    ──────────────────────────────────────────────────────────
#    LangGraph PG API     8001    http://localhost:8001/docs
#    LangGraph PG Worker  8002    http://localhost:8002/health
#    DeepAgents Engine    8003    http://localhost:8003/health
#    Product A BFF        8080    http://localhost:8080/health
#    Postgres             5432    -
#    product-a (Vite)     5173    http://localhost:5173/
#    admin-console (Vite) 5174    http://localhost:5174/admin/
#    dev-gateway (Vite)   5180    http://localhost:5180/        ⭐ 单入口
#
#  生产 nginx 路径分发 (frontend/deploy/nginx.conf)
#    /              -> product-a       (静态资源 root)
#    /admin/        -> admin-console  (rewrite + 静态资源)
#    /product-b/    -> product-b
#    /api/engine/   -> 反代 lg-pg-api:8001
#    /api/product/  -> 反代 product-a:8080
#
# ═══════════════════════════════════════════════════════════════════════
#
#  快速开始 (首次)
#  ───────────────────────────────────────────────────────────────
#    1.  cp .env.example .env          # 填写 AGENTMESH_LLM_API_KEY 等
#    2.  make init                     # 一键: 装依赖 + 起 PG + 迁移
#    3.  make dev                      # 一键: 后端 + 前端网关
#
#  日常开发 (最常用 3 条)
#  ───────────────────────────────────────────────────────────────
#    make dev              # 一键: 后端 3 进程后台启动 + 前端 5180 网关
#    make backend-kill     # 停所有 uvicorn (make dev 已自动后台起)
#    make migrate          # 改完 models 后跑 Alembic 迁移
#
#  完整命令分类
#  ───────────────────────────────────────────────────────────────
#    初始化:    make help | init | init-backend | init-frontend
#    Postgres:  postgres-up | postgres-down | postgres-nuke | migrate
#    后端:      backend-api | backend-worker | backend-deepagents |
#               backend-producta | backend-all | backend-kill
#    前端:      frontend-gateway | frontend-producta | frontend-admin |
#               frontend-build
#    一键:      dev  (backend-all + frontend-gateway)
#    Docker:    dc-up | dc-down | dc-build | dc-logs
#    质量:      lint | lint-fix | type-check | test | test-unit | test-integration
#    清理:      clean
#
#  后端启动方式说明
#  ───────────────────────────────────────────────────────────────
#    LangGraph PG API (8001) 内部已启动 WorkerDispatchLoop
#    (engines/langgraph_pg/server/main.py:17)
#    本地开发只起 8001 即可同时覆盖 API + Worker；
#    单独起 8002 的 worker 进程仅 distributed 模式需要。
#    所以 make backend-all 默认只起 3 个核心进程，不重复起 worker。
#
#  watchdog 说明
#  ───────────────────────────────────────────────────────────────
#    DeepAgents 启动时会尝试加载 scripts/watch_reload_agents.py
#    用于 agents/ 目录 manifest.py 变更热重载。
#    未安装 watchdog 会优雅降级 (main.py:19 except ImportError)，
#    服务照常启动。需要热重载时:  uv pip install watchdog
#
# ═══════════════════════════════════════════════════════════════════════

API_PORT        = 8001
WORKER_PORT     = 8002
DEEPAGENTS_PORT = 8003
PRODUCTA_PORT   = 8080
FRONTEND_PORT   = 5180
PG_PORT         = 5432

PG_CONTAINER    = agentmesh-pg

PY        := uv run python
UVICORN   := uv run uvicorn
ALEMBIC   := uv run alembic
PNPM      := pnpm
DOCKER    := docker

GREEN  := $(shell tput -Txterm setaf 2)
YELLOW := $(shell tput -Txterm setaf 3)
CYAN   := $(shell tput -Txterm setaf 6)
RESET  := $(shell tput -Txterm sgr0)

.PHONY: help
help: ## 显示所有可用目标
	@awk 'BEGIN {FS = ":.*## "; printf "\n$(CYAN)AgentMesh Makefile$(RESET)\n\n"} \
		/^[a-zA-Z_-]+:.*?##/ { printf "  $(GREEN)%-22s$(RESET) %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

# ═══════════════════════════════════════════════════════════
#  一、初始化
# ═══════════════════════════════════════════════════════════
init: init-backend init-frontend postgres-up migrate ## 一键完成全部环境初始化

init-backend: ## 安装所有 Python workspace 包
	@echo "$(CYAN)▶ uv sync --all-extras$(RESET)"
	uv sync --all-extras

init-frontend: ## 安装前端依赖
	@echo "$(CYAN)▶ pnpm install$(RESET)"
	cd frontend && $(PNPM) install

# ═══════════════════════════════════════════════════════════
#  二、Postgres (docker)
# ═══════════════════════════════════════════════════════════
postgres-up: ## 启动 Postgres docker 容器
	@if $(DOCKER) ps -a --format '{{.Names}}' | grep -q '^$(PG_CONTAINER)$$'; then \
		echo "$(YELLOW)▶ $(PG_CONTAINER) 已存在，启动中...$(RESET)"; \
		$(DOCKER) start $(PG_CONTAINER); \
	else \
		echo "$(CYAN)▶ 新建 Postgres 容器 $(PG_CONTAINER)$(RESET)"; \
		$(DOCKER) run -d --name $(PG_CONTAINER) \
			-e POSTGRES_USER=agentmesh \
			-e POSTGRES_PASSWORD=agentmesh \
			-e POSTGRES_DB=agentmesh \
			-p $(PG_PORT):5432 postgres:16; \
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
	$(ALEMBIC) upgrade head --config engines/langgraph_pg/alembic.ini
	@echo "$(GREEN)✔ 迁移完成$(RESET)"

# ═══════════════════════════════════════════════════════════
#  三、后端服务
# ═══════════════════════════════════════════════════════════
backend-api: ## LangGraph PG API + 内置 Worker (port $(API_PORT))
	$(UVICORN) agentmesh.engines.langgraph_pg.server.main:app \
		--host 0.0.0.0 --port $(API_PORT) --reload

backend-worker: ## LangGraph PG 分布式 Worker (port $(WORKER_PORT))
	$(UVICORN) agentmesh.engines.langgraph_pg.worker.main:app \
		--host 0.0.0.0 --port $(WORKER_PORT) --reload

backend-deepagents: ## DeepAgents 引擎 (port $(DEEPAGENTS_PORT))
	$(UVICORN) agentmesh.engines.deepagents.server.main:app \
		--host 0.0.0.0 --port $(DEEPAGENTS_PORT) --reload

backend-producta: ## Product A BFF (port $(PRODUCTA_PORT))
	$(UVICORN) agentmesh.apps.product_a.server.main:app \
		--host 0.0.0.0 --port $(PRODUCTA_PORT) --reload

backend-all: ## 后台并行启动 3 个核心后端 [api, deepagents, producta]
	@echo "$(CYAN)▶ 后台启动 LangGraph PG API ...$(RESET)"
	@$(UVICORN) agentmesh.engines.langgraph_pg.server.main:app \
		--host 0.0.0.0 --port $(API_PORT) --reload &
	@echo "$(CYAN)▶ 后台启动 DeepAgents ...$(RESET)"
	@$(UVICORN) agentmesh.engines.deepagents.server.main:app \
		--host 0.0.0.0 --port $(DEEPAGENTS_PORT) --reload &
	@echo "$(CYAN)▶ 后台启动 Product A ...$(RESET)"
	@$(UVICORN) agentmesh.apps.product_a.server.main:app \
		--host 0.0.0.0 --port $(PRODUCTA_PORT) --reload &
	@echo "$(GREEN)✔ 后端 3 进程已后台启动$(RESET)"
	@echo "   api         -> http://localhost:$(API_PORT)/docs"
	@echo "   deepagents  -> http://localhost:$(DEEPAGENTS_PORT)/health"
	@echo "   product-a   -> http://localhost:$(PRODUCTA_PORT)/health"

backend-kill: ## 停止所有 uvicorn 进程
	-@pkill -f "uvicorn.*agentmesh" 2>/dev/null || true
	@echo "$(GREEN)✔ 所有后端进程已终止$(RESET)"

# ═══════════════════════════════════════════════════════════
#  四、前端
# ═══════════════════════════════════════════════════════════
frontend: ## 同时启动 product-a + admin-console (双端口 5173/5174)
	cd frontend && $(PNPM) dev

frontend-producta: ## 只启动 product-a (port 5173)
	cd frontend && $(PNPM) dev:product-a

frontend-admin: ## 只启动 admin-console (port 5174)
	cd frontend && $(PNPM) dev:admin

frontend-gateway: ## 前端 + 合并网关 (单入口 port $(FRONTEND_PORT)，对齐生产 nginx)
	cd frontend && $(PNPM) dev:gateway

frontend-build: ## 构建所有前端到 frontend/deploy/dist/
	cd frontend && $(PNPM) build

# ═══════════════════════════════════════════════════════════
#  五、一键开发
# ═══════════════════════════════════════════════════════════
dev: backend-all frontend-gateway ## 一键全栈: 后端 3 进程 + 前端 5180 网关
	@echo ""
	@echo "$(GREEN)══════════════════════════════════════════════$(RESET)"
	@echo "$(GREEN)  AgentMesh 本地开发环境已启动$(RESET)"
	@echo "$(GREEN)══════════════════════════════════════════════$(RESET)"
	@echo "  前端 (单入口)  -> http://localhost:$(FRONTEND_PORT)"
	@echo "  后端 API       -> http://localhost:$(API_PORT)/docs"
	@echo "  DeepAgents     -> http://localhost:$(DEEPAGENTS_PORT)/health"
	@echo "  Product A      -> http://localhost:$(PRODUCTA_PORT)/health"
	@echo "$(YELLOW)  Ctrl+C 停后端；前端网关需单独 Ctrl+C$(RESET)"

# ═══════════════════════════════════════════════════════════
#  六、Docker 全栈
# ═══════════════════════════════════════════════════════════
dc-up: ## docker compose up -d 全栈
	docker compose up -d

dc-down: ## docker compose down
	docker compose down

dc-build: ## docker compose up -d --build
	docker compose up -d --build

dc-logs: ## docker compose logs -f
	docker compose logs -f

# ═══════════════════════════════════════════════════════════
#  七、质量 & 测试
# ═══════════════════════════════════════════════════════════
lint: ## Ruff 代码检查
	uv run ruff check .

lint-fix: ## Ruff 自动修复 + 格式化
	uv run ruff check --fix . && uv run ruff format .

type-check: ## 前后端类型检查
	cd frontend && $(PNPM) type-check

test: ## pytest 全量测试
	uv run pytest tests -v

test-unit: ## 只跑 unit 标记
	uv run pytest tests -v -m unit

test-integration: ## 只跑 integration 标记
	uv run pytest tests -v -m integration

# ═══════════════════════════════════════════════════════════
#  八、清理
# ═══════════════════════════════════════════════════════════
clean: backend-kill ## 清理临时文件、缓存、进程
	-@find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	-@find . -type d -name .pytest_cache -exec rm -rf {} + 2>/dev/null || true
	-@find . -type d -name .ruff_cache -exec rm -rf {} + 2>/dev/null || true
	-@find frontend -type d -name .vite -exec rm -rf {} + 2>/dev/null || true
	-@rm -rf frontend/deploy/dist 2>/dev/null || true
	@echo "$(GREEN)✔ 清理完成$(RESET)"