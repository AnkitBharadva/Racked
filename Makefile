PYTHON ?= python
COMPOSE ?= docker compose
s ?= api

.PHONY: up down logs test test-leakage test-pdf test-eval lint seed ingest setup-vectors models

up:
	$(COMPOSE) up --build --wait

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs --follow $(s)

test:
	$(PYTHON) -m pytest -m "unit or integration"

test-leakage:
	$(COMPOSE) run --rm seed
	$(COMPOSE) run --rm leakage
	$(MAKE) test-pdf

test-pdf: setup-vectors
	$(PYTHON) scripts/make_fixtures.py .cache/pdf-fixtures
	$(COMPOSE) run --rm seed
	$(COMPOSE) run --rm pdf-leakage

test-eval:
	@echo "Evaluation begins in Phase 12."
	@exit 1

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m mypy src

seed:
	$(COMPOSE) run --rm seed

setup-vectors:
	$(COMPOSE) exec -T worker python -m securerag.vectorstore.setup

models:
	$(COMPOSE) run --rm --no-deps api python -m securerag.embeddings.assets

ingest:
	$(PYTHON) scripts/ingest_pdf.py "$(f)"
