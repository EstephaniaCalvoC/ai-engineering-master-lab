# Thin wrappers around docker compose. Run them from this folder (project/).
# docker-compose.yml is a dry run for now: mock LLM, no provider calls, no API key.

.DEFAULT_GOAL := help
.PHONY: help dry-run down logs

help: ## List the available commands
	@grep -E '^[a-z-]+:.*## ' $(firstword $(MAKEFILE_LIST)) | awk -F ':.*## ' '{printf "make %-10s %s\n", $$1, $$2}'

dry-run: ## Build and start the app with the mock LLM, in the background
	docker compose up --build --detach --wait
	@echo "Dry run ready at http://localhost:8501 (stop it with: make down)"

down: ## Stop and remove the containers
	docker compose down

logs: ## Follow the logs (Ctrl+C stops following, not the app)
	docker compose logs --follow
