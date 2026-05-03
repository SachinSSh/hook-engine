# Makefile
# ─────────────────────────────────────────────────────────────────────────────
# Developer shortcuts for the Hook Mining Engine.
#
# Usage:
#   make help          Show all available commands
#   make dev           Start full development environment
#   make test          Run the full test suite
#   make crawl         Trigger a manual crawl for all platforms
#   make migrate       Run pending database migrations
# ─────────────────────────────────────────────────────────────────────────────

# ── Configuration ─────────────────────────────────────────────────────────────
SHELL         := /bin/bash
.DEFAULT_GOAL := help

# Python / uv
PYTHON        := python3
UV            := uv
PIP           := pip

# Docker
COMPOSE       := docker compose
DOCKER        := docker

# Application
APP_NAME      := hook-mining-engine
API_PORT      := 8000
DASHBOARD_PORT := 8501
FLOWER_PORT   := 5555

# Colors for terminal output
GREEN  := \033[0;32m
YELLOW := \033[0;33m
CYAN   := \033[0;36m
RED    := \033[0;31m
NC     := \033[0m  # No Color

# ─────────────────────────────────────────────────────────────────────────────
# ── HELP ──────────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

.PHONY: help
help: ## Show this help message
	@echo ""
	@echo "$(CYAN)╔══════════════════════════════════════════════╗$(NC)"
	@echo "$(CYAN)║        Hook Mining Engine — Makefile         ║$(NC)"
	@echo "$(CYAN)╚══════════════════════════════════════════════╝$(NC)"
	@echo ""
	@echo "$(YELLOW)SETUP$(NC)"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		grep -E "^(install|setup|env|spacy)" | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  $(GREEN)%-28s$(NC) %s\n", $$1, $$2}'
	@echo ""
	@echo "$(YELLOW)DEVELOPMENT$(NC)"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		grep -E "^(dev|api|worker|beat|flower|dashboard)" | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  $(GREEN)%-28s$(NC) %s\n", $$1, $$2}'
	@echo ""
	@echo "$(YELLOW)DATABASE$(NC)"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		grep -E "^(migrate|migrate-|db-|seed)" | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  $(GREEN)%-28s$(NC) %s\n", $$1, $$2}'
	@echo ""
	@echo "$(YELLOW)PIPELINE$(NC)"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		grep -E "^(crawl|extract|classify|trend|pipeline)" | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  $(GREEN)%-28s$(NC) %s\n", $$1, $$2}'
	@echo ""
	@echo "$(YELLOW)TESTING$(NC)"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		grep -E "^(test|lint|format|typecheck)" | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  $(GREEN)%-28s$(NC) %s\n", $$1, $$2}'
	@echo ""
	@echo "$(YELLOW)DOCKER$(NC)"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		grep -E "^(docker|up|down|logs|build)" | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  $(GREEN)%-28s$(NC) %s\n", $$1, $$2}'
	@echo ""


# ─────────────────────────────────────────────────────────────────────────────
# ── SETUP ─────────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

.PHONY: install
install: ## Install all Python dependencies (uv)
	@echo "$(CYAN)Installing dependencies...$(NC)"
	$(UV) sync
	@echo "$(GREEN)✓ Dependencies installed$(NC)"

.PHONY: install-dev
install-dev: ## Install development + test dependencies
	@echo "$(CYAN)Installing dev dependencies...$(NC)"
	$(UV) sync --all-extras
	@echo "$(GREEN)✓ Dev dependencies installed$(NC)"

.PHONY: setup
setup: install spacy-model pre-commit-install ## Full first-time setup
	@echo ""
	@echo "$(GREEN)╔═══════════════════════════════════════╗$(NC)"
	@echo "$(GREEN)║  Setup complete! Next steps:          ║$(NC)"
	@echo "$(GREEN)║  1. Copy .env.example to .env         ║$(NC)"
	@echo "$(GREEN)║  2. Fill in API keys in .env          ║$(NC)"
	@echo "$(GREEN)║  3. Run: make dev                     ║$(NC)"
	@echo "$(GREEN)╚═══════════════════════════════════════╝$(NC)"

.PHONY: env
env: ## Copy .env.example to .env (won't overwrite existing)
	@if [ ! -f .env ]; then \
		cp .env.example .env; \
		echo "$(GREEN)✓ .env created from .env.example$(NC)"; \
		echo "$(YELLOW)→ Edit .env and add your API keys$(NC)"; \
	else \
		echo "$(YELLOW)→ .env already exists — not overwritten$(NC)"; \
	fi

.PHONY: spacy-model
spacy-model: ## Download spaCy English model
	@echo "$(CYAN)Downloading spaCy en_core_web_sm...$(NC)"
	$(PYTHON) -m spacy download en_core_web_sm
	@echo "$(GREEN)✓ spaCy model downloaded$(NC)"

.PHONY: pre-commit-install
pre-commit-install: ## Install pre-commit hooks
	@echo "$(CYAN)Installing pre-commit hooks...$(NC)"
	pre-commit install
	@echo "$(GREEN)✓ Pre-commit hooks installed$(NC)"


# ─────────────────────────────────────────────────────────────────────────────
# ── DEVELOPMENT ───────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

.PHONY: dev
dev: ## Start full development environment (Docker)
	@echo "$(CYAN)Starting Hook Mining Engine development stack...$(NC)"
	$(COMPOSE) up -d postgres redis
	@echo "$(YELLOW)Waiting for databases to be healthy...$(NC)"
	@sleep 5
	$(MAKE) migrate
	$(MAKE) seed
	$(COMPOSE) up -d api worker beat flower dashboard prometheus grafana
	@echo ""
	@echo "$(GREEN)╔═══════════════════════════════════════════╗$(NC)"
	@echo "$(GREEN)║  Development stack running:               ║$(NC)"
	@echo "$(GREEN)║  API:        http://localhost:$(API_PORT)        ║$(NC)"
	@echo "$(GREEN)║  Docs:       http://localhost:$(API_PORT)/docs   ║$(NC)"
	@echo "$(GREEN)║  Dashboard:  http://localhost:$(DASHBOARD_PORT)       ║$(NC)"
	@echo "$(GREEN)║  Flower:     http://localhost:$(FLOWER_PORT)       ║$(NC)"
	@echo "$(GREEN)║  Grafana:    http://localhost:3000         ║$(NC)"
	@echo "$(GREEN)║  Prometheus: http://localhost:9090         ║$(NC)"
	@echo "$(GREEN)╚═══════════════════════════════════════════╝$(NC)"

.PHONY: api
api: ## Start only the FastAPI server (local, no Docker)
	@echo "$(CYAN)Starting FastAPI development server...$(NC)"
	uvicorn src.library.api.main:app \
		--reload \
		--host 0.0.0.0 \
		--port $(API_PORT) \
		--log-level debug

.PHONY: worker
worker: ## Start Celery worker (local, no Docker)
	@echo "$(CYAN)Starting Celery worker...$(NC)"
	celery -A src.pipeline.celery_app.celery_app worker \
		--loglevel=info \
		--concurrency=4 \
		--queues=crawl,extract,classify,trend,default \
		--hostname=worker-local@%h

.PHONY: beat
beat: ## Start Celery beat scheduler (local, no Docker)
	@echo "$(CYAN)Starting Celery beat...$(NC)"
	celery -A src.pipeline.celery_app.celery_app beat \
		--loglevel=info

.PHONY: flower
flower: ## Start Flower monitoring UI (local, no Docker)
	@echo "$(CYAN)Starting Flower at http://localhost:$(FLOWER_PORT)$(NC)"
	celery -A src.pipeline.celery_app.celery_app flower \
		--port=$(FLOWER_PORT)

.PHONY: dashboard
dashboard: ## Start Streamlit dashboard (local, no Docker)
	@echo "$(CYAN)Starting Streamlit dashboard at http://localhost:$(DASHBOARD_PORT)$(NC)"
	streamlit run src/library/dashboard/app.py \
		--server.port $(DASHBOARD_PORT) \
		--server.address 0.0.0.0


# ─────────────────────────────────────────────────────────────────────────────
# ── DATABASE ──────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

.PHONY: migrate
migrate: ## Run all pending Alembic migrations
	@echo "$(CYAN)Running database migrations...$(NC)"
	alembic upgrade head
	@echo "$(GREEN)✓ Migrations complete$(NC)"

.PHONY: migrate-down
migrate-down: ## Rollback one migration
	@echo "$(YELLOW)Rolling back one migration...$(NC)"
	alembic downgrade -1

.PHONY: migrate-history
migrate-history: ## Show migration history
	alembic history --verbose

.PHONY: migrate-current
migrate-current: ## Show current migration revision
	alembic current

.PHONY: migrate-generate
migrate-generate: ## Generate a new Alembic migration (NAME= required)
	@if [ -z "$(NAME)" ]; then \
		echo "$(RED)Error: NAME is required. Usage: make migrate-generate NAME=description_here$(NC)"; \
		exit 1; \
	fi
	alembic revision --autogenerate -m "$(NAME)"
	@echo "$(GREEN)✓ Migration generated$(NC)"

.PHONY: db-reset
db-reset: ## ⚠️  Drop and recreate the database (DESTROYS ALL DATA)
	@echo "$(RED)WARNING: This will DESTROY ALL DATA in the database!$(NC)"
	@read -p "Type 'yes' to confirm: " confirm && [ "$$confirm" = "yes" ] || exit 1
	@echo "$(CYAN)Resetting database...$(NC)"
	$(COMPOSE) exec postgres psql -U hme_user -c "DROP DATABASE IF EXISTS hook_mining"
	$(COMPOSE) exec postgres psql -U hme_user -c "CREATE DATABASE hook_mining"
	$(MAKE) migrate
	$(MAKE) seed
	@echo "$(GREEN)✓ Database reset complete$(NC)"

.PHONY: seed
seed: ## Seed hook pattern taxonomy into database
	@echo "$(CYAN)Seeding hook pattern taxonomy...$(NC)"
	$(PYTHON) scripts/seed_pattern_taxonomy.py
	@echo "$(GREEN)✓ Pattern taxonomy seeded$(NC)"

.PHONY: db-shell
db-shell: ## Open PostgreSQL interactive shell
	$(COMPOSE) exec postgres psql -U hme_user -d hook_mining


# ─────────────────────────────────────────────────────────────────────────────
# ── PIPELINE ──────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

.PHONY: crawl
crawl: ## Run full crawl pipeline for all platforms (manual trigger)
	@echo "$(CYAN)Triggering full pipeline crawl...$(NC)"
	$(PYTHON) scripts/run_single_crawl.py --source all
	@echo "$(GREEN)✓ Crawl triggered$(NC)"

.PHONY: crawl-reddit
crawl-reddit: ## Run crawl for Reddit only
	@echo "$(CYAN)Triggering Reddit crawl...$(NC)"
	$(PYTHON) scripts/run_single_crawl.py --source reddit

.PHONY: crawl-hackernews
crawl-hackernews: ## Run crawl for HackerNews only
	@echo "$(CYAN)Triggering HackerNews crawl...$(NC)"
	$(PYTHON) scripts/run_single_crawl.py --source hackernews

.PHONY: crawl-linkedin
crawl-linkedin: ## Run crawl for LinkedIn only
	@echo "$(CYAN)Triggering LinkedIn crawl...$(NC)"
	$(PYTHON) scripts/run_single_crawl.py --source linkedin

.PHONY: crawl-twitter
crawl-twitter: ## Run crawl for Twitter/X only
	@echo "$(CYAN)Triggering Twitter crawl...$(NC)"
	$(PYTHON) scripts/run_single_crawl.py --source twitter

.PHONY: extract
extract: ## Run hook extraction on all unprocessed posts
	@echo "$(CYAN)Running extract batch task...$(NC)"
	celery -A src.pipeline.celery_app.celery_app call \
		src.pipeline.tasks.extract_task.run_extract_batch \
		--queue=extract

.PHONY: classify
classify: ## Run hook classification on all unclassified hooks
	@echo "$(CYAN)Running classify batch task...$(NC)"
	celery -A src.pipeline.celery_app.celery_app call \
		src.pipeline.tasks.classify_task.run_classify_batch \
		--queue=classify

.PHONY: trend
trend: ## Run weekly trend analysis
	@echo "$(CYAN)Running trend analysis task...$(NC)"
	celery -A src.pipeline.celery_app.celery_app call \
		src.pipeline.tasks.trend_task.run_weekly_trends \
		--queue=trend

.PHONY: pipeline
pipeline: crawl extract classify trend ## Run full pipeline: crawl → extract → classify → trend
	@echo "$(GREEN)✓ Full pipeline complete$(NC)"

.PHONY: backfill-embeddings
backfill-embeddings: ## Generate embeddings for hooks missing them
	@echo "$(CYAN)Backfilling hook embeddings...$(NC)"
	$(PYTHON) scripts/backfill_embeddings.py
	@echo "$(GREEN)✓ Embeddings backfilled$(NC)"

.PHONY: export
export: ## Export full hook library to CSV
	@echo "$(CYAN)Exporting hook library...$(NC)"
	$(PYTHON) scripts/export_hook_library.py
	@echo "$(GREEN)✓ Library exported$(NC)"


# ─────────────────────────────────────────────────────────────────────────────
# ── TESTING ───────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

.PHONY: test
test: ## Run full test suite (unit + integration)
	@echo "$(CYAN)Running test suite...$(NC)"
	pytest tests/ \
		--asyncio-mode=auto \
		--verbose \
		--tb=short \
		--cov=src \
		--cov-report=term-missing \
		--cov-report=html:reports/coverage \
		--cov-fail-under=80
	@echo "$(GREEN)✓ Tests complete$(NC)"

.PHONY: test-unit
test-unit: ## Run unit tests only (fast, no external dependencies)
	@echo "$(CYAN)Running unit tests...$(NC)"
	pytest tests/unit/ \
		--asyncio-mode=auto \
		--verbose \
		--tb=short \
		-x

.PHONY: test-integration
test-integration: ## Run integration tests (requires running DB + Redis)
	@echo "$(CYAN)Running integration tests...$(NC)"
	pytest tests/integration/ \
		--asyncio-mode=auto \
		--verbose \
		--tb=short

.PHONY: test-coverage
test-coverage: ## Run tests and open HTML coverage report
	$(MAKE) test
	open reports/coverage/index.html 2>/dev/null || \
		xdg-open reports/coverage/index.html 2>/dev/null || \
		echo "Open reports/coverage/index.html in your browser"

.PHONY: lint
lint: ## Run ruff linter
	@echo "$(CYAN)Running ruff linter...$(NC)"
	ruff check src/ tests/ scripts/
	@echo "$(GREEN)✓ Lint passed$(NC)"

.PHONY: format
format: ## Auto-format code with ruff + black
	@echo "$(CYAN)Formatting code...$(NC)"
	ruff check --fix src/ tests/ scripts/
	black src/ tests/ scripts/
	@echo "$(GREEN)✓ Code formatted$(NC)"

.PHONY: typecheck
typecheck: ## Run mypy type checking
	@echo "$(CYAN)Running type checks...$(NC)"
	mypy src/ \
		--ignore-missing-imports \
		--no-strict-optional \
		--warn-return-any
	@echo "$(GREEN)✓ Type checks passed$(NC)"

.PHONY: check
check: lint typecheck test-unit ## Run all quality checks (lint + types + unit tests)
	@echo "$(GREEN)✓ All quality checks passed$(NC)"


# ─────────────────────────────────────────────────────────────────────────────
# ── DOCKER ────────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

.PHONY: build
build: ## Build Docker production image
	@echo "$(CYAN)Building production Docker image...$(NC)"
	$(DOCKER) build \
		--target production \
		--tag $(APP_NAME):latest \
		--tag $(APP_NAME):$(shell git rev-parse --short HEAD 2>/dev/null || echo "local") \
		.
	@echo "$(GREEN)✓ Image built: $(APP_NAME):latest$(NC)"

.PHONY: build-dev
build-dev: ## Build Docker development image
	@echo "$(CYAN)Building development Docker image...$(NC)"
	$(DOCKER) build --target development --tag $(APP_NAME):dev .

.PHONY: up
up: ## Start all Docker services
	$(COMPOSE) up -d
	@echo "$(GREEN)✓ All services started$(NC)"

.PHONY: up-infra
up-infra: ## Start only infrastructure (postgres + redis)
	$(COMPOSE) up -d postgres redis
	@echo "$(GREEN)✓ Infrastructure started$(NC)"

.PHONY: down
down: ## Stop all Docker services
	$(COMPOSE) down
	@echo "$(GREEN)✓ All services stopped$(NC)"

.PHONY: down-volumes
down-volumes: ## ⚠️  Stop all services and DELETE all volumes
	@echo "$(RED)WARNING: This will delete all data volumes!$(NC)"
	@read -p "Type 'yes' to confirm: " confirm && [ "$$confirm" = "yes" ] || exit 1
	$(COMPOSE) down -v
	@echo "$(GREEN)✓ Services stopped and volumes removed$(NC)"

.PHONY: logs
logs: ## Tail logs from all services
	$(COMPOSE) logs -f --tail=100

.PHONY: logs-api
logs-api: ## Tail API server logs
	$(COMPOSE) logs -f --tail=100 api

.PHONY: logs-worker
logs-worker: ## Tail Celery worker logs
	$(COMPOSE) logs -f --tail=100 worker

.PHONY: logs-beat
logs-beat: ## Tail Celery beat logs
	$(COMPOSE) logs -f --tail=100 beat

.PHONY: ps
ps: ## Show running containers and their health status
	$(COMPOSE) ps

.PHONY: restart
restart: ## Restart all services
	$(COMPOSE) restart
	@echo "$(GREEN)✓ Services restarted$(NC)"

.PHONY: restart-api
restart-api: ## Restart API server only
	$(COMPOSE) restart api

.PHONY: shell-api
shell-api: ## Open shell in the API container
	$(COMPOSE) exec api /bin/bash

.PHONY: shell-worker
shell-worker: ## Open shell in the worker container
	$(COMPOSE) exec worker /bin/bash


# ─────────────────────────────────────────────────────────────────────────────
# ── UTILITIES ─────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

.PHONY: clean
clean: ## Remove Python cache files and build artifacts
	@echo "$(CYAN)Cleaning build artifacts...$(NC)"
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null; true
	find . -type f -name "*.pyc" -delete 2>/dev/null; true
	find . -type f -name "*.pyo" -delete 2>/dev/null; true
	find . -type d -name "*.egg-info" -exec rm -rf {} + 2>/dev/null; true
	find . -type d -name ".pytest_cache" -exec rm -rf {} + 2>/dev/null; true
	find . -type d -name ".mypy_cache" -exec rm -rf {} + 2>/dev/null; true
	find . -type d -name ".ruff_cache" -exec rm -rf {} + 2>/dev/null; true
	rm -rf reports/ dist/ build/ htmlcov/ .coverage 2>/dev/null; true
	@echo "$(GREEN)✓ Clean complete$(NC)"

.PHONY: health
health: ## Check health of all running services
	@echo "$(CYAN)Checking service health...$(NC)"
	@echo ""
	@echo "API:"
	@curl -s http://localhost:$(API_PORT)/health | python3 -m json.tool 2>/dev/null || echo "  $(RED)API not reachable$(NC)"
	@echo ""
	@echo "Readiness:"
	@curl -s http://localhost:$(API_PORT)/ready | python3 -m json.tool 2>/dev/null || echo "  $(RED)Readiness check failed$(NC)"

.PHONY: version
version: ## Show application version and git info
	@echo "App:    $(APP_NAME)"
	@echo "Python: $$(python3 --version)"
	@echo "Git:    $$(git rev-parse --short HEAD 2>/dev/null || echo 'not a git repo')"
	@echo "Branch: $$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo 'unknown')"