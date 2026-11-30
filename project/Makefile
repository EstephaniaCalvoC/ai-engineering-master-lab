# Thin wrappers around docker compose. Run them from this folder (project/).
# docker-compose.yml is a dry run for now: mock LLM, no provider calls, no provider API key.
# The real-* commands use docker-compose.real.yml, which calls real providers (billed).

# The key the frontend and the backend share. Without one in the shell, each make call
# generates its own, so none is committed.
ifeq ($(strip $(BACKEND_API_KEY)),)
BACKEND_API_KEY := $(shell od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
endif
export BACKEND_API_KEY

.DEFAULT_GOAL := help
.PHONY: help dry-run down logs real-up real-down

help: ## List the available commands
	@grep -E '^[a-z-]+:.*## ' $(firstword $(MAKEFILE_LIST)) | awk -F ':.*## ' '{printf "make %-10s %s\n", $$1, $$2}'

dry-run: ## Build and start the app with the mock LLM, in the background
	docker compose up --build --detach --wait
	@echo "Dry run ready at http://localhost:8501 (stop it with: make down)"

down: ## Stop and remove the containers
	docker compose down

logs: ## Follow the logs (Ctrl+C stops following, not the app)
	docker compose logs --follow

real-up: ## Build and start the app with real providers (billed), in the background
	docker compose -f docker-compose.real.yml up --build --detach --wait
	@echo "Ready at http://localhost:8501, calls are billed (stop it with: make real-down)"

real-down: ## Stop and remove the real-provider containers (images are kept)
	docker compose -f docker-compose.real.yml down
