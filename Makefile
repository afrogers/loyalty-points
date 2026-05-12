# Loyalty Points — bootstrap + dev tasks

SHELL          := /bin/bash
.SHELLFLAGS    := -eu -o pipefail -c
.DEFAULT_GOAL  := help

# ---- Config (override on command line, e.g. `make run PORT=9000`) ----
PG_FORMULA     ?= postgresql@16
PG_BIN         := $(shell brew --prefix 2>/dev/null)/opt/$(PG_FORMULA)/bin
DB_NAME        ?= loyalty
DB_USER        ?= $(shell whoami)
DB_HOST        ?= localhost
DB_PORT        ?= 5432
DATABASE_URL   ?= postgresql://$(DB_USER)@$(DB_HOST):$(DB_PORT)/$(DB_NAME)

PORT           ?= 8080
HOST           ?= 127.0.0.1

export DATABASE_URL

# ---- Meta ----
.PHONY: help
help: ## Show available targets
	@awk 'BEGIN {FS = ":.*##"; printf "Targets:\n"} /^[a-zA-Z_-]+:.*?##/ { printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

# ---- Bootstrap ----
.PHONY: setup
setup: brew-check postgres-install postgres-start db-create uv-install py-install init
	@echo "✓ Project initialized. Try: make run"

.PHONY: brew-check
brew-check:
	@command -v brew >/dev/null || { \
	  echo "Homebrew is required. Install from https://brew.sh"; exit 1; }

.PHONY: postgres-install
postgres-install: brew-check ## Install Postgres via Homebrew
	@if brew list --formula | grep -q "^$(PG_FORMULA)$$"; then \
	  echo "✓ $(PG_FORMULA) already installed"; \
	else \
	  echo "→ Installing $(PG_FORMULA)..."; \
	  brew install $(PG_FORMULA); \
	fi

.PHONY: postgres-start
postgres-start: ## Start Postgres as a background service
	@brew services start $(PG_FORMULA) >/dev/null
	@echo "→ Waiting for Postgres on $(DB_HOST):$(DB_PORT)..."
	@for i in {1..30}; do \
	  $(PG_BIN)/pg_isready -h $(DB_HOST) -p $(DB_PORT) >/dev/null 2>&1 && exit 0; \
	  sleep 1; \
	done; echo "Postgres did not come up"; exit 1

.PHONY: postgres-stop
postgres-stop: ## Stop the Postgres service
	@brew services stop $(PG_FORMULA) >/dev/null || true

.PHONY: db-create
db-create: ## Create the application database (idempotent)
	@if $(PG_BIN)/psql -h $(DB_HOST) -p $(DB_PORT) -U $(DB_USER) -lqt \
	     | cut -d \| -f 1 | grep -qw $(DB_NAME); then \
	  echo "✓ Database '$(DB_NAME)' already exists"; \
	else \
	  echo "→ Creating database '$(DB_NAME)'..."; \
	  $(PG_BIN)/createdb -h $(DB_HOST) -p $(DB_PORT) -U $(DB_USER) $(DB_NAME); \
	fi

.PHONY: db-drop
db-drop: ## Drop the application database (DESTRUCTIVE)
	@$(PG_BIN)/dropdb --if-exists -h $(DB_HOST) -p $(DB_PORT) -U $(DB_USER) $(DB_NAME)

.PHONY: db-reset
db-reset: db-drop db-create init ## Drop, recreate, and re-run initialization

.PHONY: psql
psql: ## Open a psql shell against the app DB
	@$(PG_BIN)/psql "$(DATABASE_URL)"

# ---- Python ----
.PHONY: uv-install
uv-install:
	@command -v uv >/dev/null || { \
	  echo "→ Installing uv..."; \
	  curl -LsSf https://astral.sh/uv/install.sh | sh; \
	}
	@echo "✓ uv ready ($$(uv --version))"

.PHONY: py-install
py-install: ## Sync the Python virtualenv from pyproject.toml
	@uv sync

.PHONY: init
init: ## Initialize application resources
	@uv run python scripts/init.py

.PHONY: smoke-test
smoke-test: ## Run the end-to-end smoke test against a live DB
	@uv run python scripts/smoke_test.py

# ---- Run ----
.PHONY: run
run: ## Start the REST API server
	@uv run python -m loyalty.server --host $(HOST) --port $(PORT)

.PHONY: cli
cli: ## Run the CLI (use `make cli ARGS="balance --user=alice"`)
	@uv run points $(ARGS)

# ---- Cleanup ----
.PHONY: clean
clean: ## Remove the venv and caches
	@rm -rf .venv .ruff_cache __pycache__ */__pycache__
