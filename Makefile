# paperProof developer commands. Windows: run from Git Bash with `make`
# installed, or use the docker compose commands in README directly.
SHELL := bash
COMPOSE := docker compose -f deploy/docker-compose.yml --env-file .env
# 127.0.0.1, not localhost: libpq may try ::1 first and hang on Windows.
ADMIN_DSN ?= postgresql://postgres:$$(grep ^POSTGRES_PASSWORD= .env | cut -d= -f2)@127.0.0.1:5432/paperproof

.PHONY: env up down logs ps seed smoke test test-go test-py lint lint-go lint-py lint-web sqlc

env:
	@test -f .env || (cp .env.example .env && echo "created .env from .env.example")

up: env
	$(COMPOSE) up -d --build --wait --wait-timeout 300

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=100

ps:
	$(COMPOSE) ps

# Create a tenant and print its API key.
seed:
	$(COMPOSE) run --rm -T ppctl create-tenant -name "$${NAME:-dev}"

smoke:
	./scripts/smoke.sh

test: test-go test-py

test-go:
	cd api && PP_TEST_ADMIN_DATABASE_URL="$(ADMIN_DSN)" go test ./...

test-py:
	cd worker && PP_TEST_ADMIN_DATABASE_URL="$(ADMIN_DSN)" uv run pytest -q

lint: lint-go lint-py lint-web

lint-go:
	cd api && test -z "$$(gofmt -l .)" && go vet ./...

lint-py:
	cd worker && uv run ruff check . && uv run ruff format --check . && uv run mypy

lint-web:
	cd web && npm run typecheck

# Regenerate api/internal/store/*.gen.go after changing migrations or queries.
sqlc:
	docker run --rm -v "$$(pwd):/src" -w /src/api sqlc/sqlc:1.29.0 generate
