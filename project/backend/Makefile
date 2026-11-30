PORT ?= 8002
# `make dry-run DRY_RUN_TRACING=true` sends the dry run's traces, content included, to Arize
DRY_RUN_TRACING ?= false

# Settings of the dry run. Shell variables take priority over the local settings file,
# so these apply to this run only. The empty fallback turns off any configured one,
# and tracing is off by default to keep invented replies out of Arize. The mock needs APP_ENV=development.
DRY_RUN_ENV = APP_ENV=development \
	MAIN_LLM_PROVIDER=mock \
	MAIN_LLM_MODEL=mock-1 \
	FALLBACK_LLM_PROVIDER= \
	TRACING_ENABLED=$(DRY_RUN_TRACING)

.DEFAULT_GOAL := help
.PHONY: help dry-run

help: ## List the available commands
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "make %-10s %s\n", $$1, $$2}'

dry-run: ## Run the server with the mock LLM: no provider calls, no cost (PORT=8002)
	$(DRY_RUN_ENV) uv run uvicorn app.main:app --reload --port $(PORT)
