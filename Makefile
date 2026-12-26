PYTHON ?= python
COMPOSE ?= docker compose
s ?= api

.PHONY: up down logs test test-leakage test-pdf test-audio test-dbrows test-retrieval test-eval lint seed ingest setup-vectors models vlm-models vlm-fallback-models test-images
.PHONY: test-graph test-generation test-e2e test-ui test-redteam test-faults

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
	$(COMPOSE) run --rm pdf-leakage python /checks/check_images.py --if-configured
	$(COMPOSE) run --rm pdf-leakage python /checks/check_audio.py
	$(COMPOSE) run --rm dbrows-leakage
	$(COMPOSE) run --rm retrieval-leakage
	$(COMPOSE) run --rm graph-leakage
	$(MAKE) test-generation
	$(MAKE) test-e2e
	$(MAKE) test-redteam

test-pdf: setup-vectors
	$(PYTHON) scripts/make_fixtures.py .cache/pdf-fixtures
	$(COMPOSE) run --rm seed
	$(COMPOSE) run --rm pdf-leakage

test-images: setup-vectors
	$(PYTHON) scripts/make_fixtures.py .cache/pdf-fixtures
	$(COMPOSE) run --rm seed
	$(COMPOSE) run --rm pdf-leakage python /checks/check_images.py

test-audio: setup-vectors
	$(COMPOSE) run --rm seed
	$(COMPOSE) run --rm pdf-leakage python /checks/check_audio.py

test-dbrows: setup-vectors
	$(COMPOSE) run --rm seed
	$(COMPOSE) run --rm dbrows-leakage

test-retrieval: setup-vectors
	$(PYTHON) scripts/make_fixtures.py .cache/pdf-fixtures
	$(COMPOSE) run --rm retrieval-leakage

test-graph: setup-vectors
	$(COMPOSE) run --rm seed
	$(COMPOSE) run --rm graph-leakage

test-generation:
	$(COMPOSE) run --rm retrieval-leakage python /checks/check_generation.py

test-e2e:
	$(PYTHON) scripts/make_fixtures.py .cache/pdf-fixtures
	$(COMPOSE) run --rm seed
	$(COMPOSE) run --rm retrieval-leakage python /integration/test_e2e.py

test-ui:
	$(COMPOSE) exec -T frontend python - /app/frontend.py < tests/integration/check_ui.py

test-redteam:
	$(COMPOSE) run --rm retrieval-leakage python /checks/redteam/check.py
	$(PYTHON) scripts/check_logs.py $(COMPOSE)

test-eval:
	$(COMPOSE) exec -T worker python -m securerag.vectorstore.setup --verify
	$(COMPOSE) run --rm -T retrieval-leakage python /eval_runner.py

test-faults:
	$(PYTHON) scripts/check_outages.py $(COMPOSE)

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m mypy src

seed:
	$(COMPOSE) run --rm seed

setup-vectors:
	$(COMPOSE) exec -T worker python -m securerag.vectorstore.setup

models:
	$(COMPOSE) run --rm --no-deps api python -m securerag.embeddings.assets

vlm-models:
	$(COMPOSE) run --rm --no-deps vlm-fetch hf download Qwen/Qwen3-VL-4B-Instruct --cache-dir /home/app/vlm-cache

vlm-fallback-models:
	$(COMPOSE) run --rm --no-deps vlm-fetch hf download Qwen/Qwen3-VL-2B-Instruct-GGUF Qwen3VL-2B-Instruct-Q4_K_M.gguf mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf --revision 52d6c8ffea26cc873ac5ad116f8631268d7eb503 --local-dir /home/app/vlm-fallback

ingest:
	$(PYTHON) scripts/ingest_pdf.py "$(f)"
