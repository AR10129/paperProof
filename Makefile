# paperProof developer commands. Windows: run from Git Bash with `make`
# installed, or use the docker compose commands in README directly.
SHELL := bash
COMPOSE := docker compose -f deploy/docker-compose.yml --env-file .env
# 127.0.0.1, not localhost: libpq may try ::1 first and hang on Windows.
ADMIN_DSN ?= postgresql://postgres:$$(grep ^POSTGRES_PASSWORD= .env | cut -d= -f2)@127.0.0.1:5432/paperproof

.PHONY: eval eval-parse eval-diff eval-gate worker-test-image test-worker-image bakeoff env up down logs ps seed user smoke test test-go test-py lint lint-go lint-py lint-web sqlc demo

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

# A login for the web app: make user TENANT=ten_... EMAIL=you@example.com ROLE=admin
user:
	$(COMPOSE) run --rm -T ppctl create-user -tenant "$(TENANT)" -email "$(EMAIL)" -role "$${ROLE:-reviewer}"

# The whole system with six made-up documents in it, and a login. This is what Codespaces runs.
demo: up
	bash scripts/demo.sh

smoke:
	./scripts/smoke.sh

test: test-go test-py

test-go:
	cd api && PP_TEST_ADMIN_DATABASE_URL="$(ADMIN_DSN)" go test ./...

test-py:
	cd worker && PP_TEST_ADMIN_DATABASE_URL="$(ADMIN_DSN)" uv run pytest -q

# Worker test image: the full suite incl. qpdf/tesseract/libreoffice/docling (needs `make up` for Postgres).
WORKER_TEST_IMAGE := paperproof-worker:test
worker-test-image:
	docker build --target test --build-context schemas=schemas --build-context migrations=migrations \
	  --build-context prompts=prompts \
	  -f deploy/Dockerfile.worker -t $(WORKER_TEST_IMAGE) worker

test-worker-image: worker-test-image
	docker run --rm --network paperproof_default \
	  -e PP_TEST_ADMIN_DATABASE_URL="postgresql://postgres:$$(grep ^POSTGRES_PASSWORD= .env | cut -d= -f2)@postgres:5432/paperproof" \
	  $(WORKER_TEST_IMAGE) pytest -q -ra

# M2 parser bake-off (ADR-0019): 50 synthetic docs, both parsers; report in evals/reports/m2-parser-bakeoff/.
bakeoff: worker-test-image
	docker run --rm -v "$(CURDIR)/evals/reports/m2-parser-bakeoff:/out" $(WORKER_TEST_IMAGE) \
	  sh -c 'python -m bakeoff.run --out /tmp/bakeoff && cp /tmp/bakeoff/REPORT.md /tmp/bakeoff/summary.json /tmp/bakeoff/results-*.json /out/'

# M4 evals (ADR-0021). Parsing needs the worker image; scoring runs on the host in seconds.
SPLIT ?= dev
SUBSET ?= small
EXTRACTOR ?= pipeline
# Runs as the calling user: the image's own user cannot write to evals/cache on a Linux host.
eval-parse: worker-test-image
	mkdir -p evals/cache
	docker run --rm --network none --memory 4200m --user "$$(id -u):$$(id -g)" -e HOME=/tmp -e PP_REPO_ROOT=/repo \
	  -v "$(CURDIR)/data/raw:/repo/data/raw:ro" -v "$(CURDIR)/data/cases:/repo/data/cases:ro" \
	  -v "$(CURDIR)/data/synthetic:/repo/data/synthetic:ro" -v "$(CURDIR)/evals/subsets:/repo/evals/subsets:ro" \
	  -v "$(CURDIR)/evals/cache:/repo/evals/cache" $(WORKER_TEST_IMAGE) python -m ppeval parse $(SPLIT)/$(SUBSET)

eval:
	cd worker && uv run python -m ppeval run --split $(SPLIT) --subset $(SUBSET) --extractor $(EXTRACTOR) $(if $(MODEL),--model $(MODEL))

eval-diff:
	cd worker && uv run python -m ppeval diff $(A) $(B)

eval-gate:
	cd worker && uv run python -m ppeval gate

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
