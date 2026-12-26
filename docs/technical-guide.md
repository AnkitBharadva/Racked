# Racked technical guide

This guide covers local operation, the HTTP contract, model configuration, and verification. For data flow and access-control implementation, see the [architecture reference](architecture.md).

## Local setup

### Start the PDF demo

Use Docker with Compose v2 and Python 3.11 or newer. GNU Make is optional if you use the equivalent Compose commands below. Docker images and model files consume several gigabytes. The native PDF path uses CPU and runs with `VLM_BASE_URL` empty.

```sh
cp .env.example .env
python -m pip install -e '.[api,dev,models]'
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build --wait
docker compose run --rm --no-deps api python -m securerag.embeddings.assets
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --force-recreate --wait worker api
docker compose exec -T worker python -m securerag.vectorstore.setup
python scripts/make_fixtures.py .cache/pdf-fixtures
docker compose run --rm seed
docker compose run --rm pdf-leakage
```

Use `Copy-Item .env.example .env` on PowerShell. The final four commands correspond to `make test-pdf`. The fixture runner uploads demo PDFs as Alice and verifies scoped retrieval and upload cleanup. The seed service reads `DEMO_PASSWORD` from `.env`. It inserts missing demo users, so changing that variable alone will leave existing password hashes in place.

| Local address | Purpose |
| --- | --- |
| `http://127.0.0.1:8501` | Streamlit search, documents, upload, and audit UI |
| `http://127.0.0.1:8000/docs` | Interactive API and request schemas |
| `http://127.0.0.1:8000/healthz` | Dependency checks, model status, and circuit-breaker state |

The development override binds only those two services to loopback and enables the account switcher when `DEMO_PASSWORD` is set. The test identities and credentials are for synthetic demo data. Set `GROQ_API_KEY` before starting the API for the interactive answer demo. Query generation sends the question and selected authorized passages to Groq. The automated `make test-e2e` path uses a mocked provider. [Demo walkthrough](demo_script.md)

### Demo identities

| Account | Tenant | Clearance | Groups | Role |
| --- | --- | --- | --- | --- |
| `alice` | `acme` | 3 | `hr` | uploader |
| `bob` | `acme` | 2 | `engineering` | reader |
| `carol` | `acme` | 2 | `finance` | reader |
| `dave` | `acme` | 4 | `exec`, `finance` | admin |
| `eve` | `acme` | 1 | None | reader |
| `mallory` | `globex` | 3 | `hr` | reader |

An admin can sync orders and read the tenant audit view. Retrieval still requires a matching grant and clearance. Mallory’s `hr` group belongs to `globex` and carries access only within that tenant. [Seed implementation](../scripts/seed_demo.py)

### Optional model paths

| Capability | Configuration | Provisioning |
| --- | --- | --- |
| Embeddings and reranker | `EMBED_PRIMARY`, `EMBED_FALLBACK`, `RERANKER_MODEL` | `make models` fetches pinned BGE-M3, Nomic, and reranker artifacts into the shared `embedding_models` volume. API and worker load the local artifacts. |
| CPU vision | `VLM_BASE_URL=http://vlm:8000/v1`, `VLM_MODEL=Qwen/Qwen3-VL-2B-Instruct` | `make vlm-fallback-models` provisions GGUF weights. Start with `--profile vlm-fallback`. |
| NVIDIA vision | Same `VLM_BASE_URL`, `VLM_MODEL=Qwen/Qwen3-VL-4B-Instruct` | Install the NVIDIA Container Toolkit, run `make vlm-models`, and start with `--profile gpu`. |
| Local audio | `WHISPER_BACKEND=local`, `WHISPER_MODEL=large-v3` or `tiny.en` | Download the selected weights into the matching folder under `WHISPER_HOST_DIR`. Compose mounts it read-only. |
| Hosted audio | `WHISPER_BACKEND=groq`, `WHISPER_GROQ_MODEL`, `GROQ_API_KEY` | The worker sends the decoded recording to Groq. |
| Hosted answers | `GROQ_API_KEY`, `GROQ_MODEL_ANSWER`, `GROQ_MODEL_EXTRACT` | The API uses the answer model to draft claims and the extract model to judge entailment. |
| Graph retrieval | `GRAPH_EXTRACTION=groq`, `GRAPH_RETRIEVAL=1`, `GROQ_API_KEY` | The worker sends chunk text for entity and relation extraction. Re-upload files or re-sync orders to populate their graph entries. |

Start only one vision profile at a time because both use the same internal service name. For the CPU profile with the demo ports enabled, configure the vision variables in `.env` before running these commands.

```sh
make vlm-fallback-models
docker compose -f docker-compose.yml -f docker-compose.dev.yml --profile vlm-fallback up -d --wait
```

For a smaller English-only audio setup, set `WHISPER_MODEL=tiny.en` and download its weights with the Hugging Face CLI.

```sh
hf download Systran/faster-whisper-tiny.en --revision 0d3d19a32d3338f10357c0889762bd8d64bbdeba --local-dir .cache/whisper/tiny.en
```

For `large-v3`, use `Systran/faster-whisper-large-v3`, revision `edaa852ec7e145841d8ffdb056a99866b5f0a478`, and `.cache/whisper/large-v3`. Adjust the destination if `WHISPER_HOST_DIR` points elsewhere. Recreate the affected services after editing `.env` so Compose applies the changes. [Compose configuration](../docker-compose.yml) · [Embedding artifacts](../src/securerag/embeddings/assets.py)

### Configuration and defaults

| Setting | Default | Operational effect |
| --- | --- | --- |
| `JWT_TTL_MINUTES` | `60` | Login token lifetime |
| `QDRANT_JWT_TTL_SECONDS` | `60` | Lifetime of a scoped read token |
| `MAX_UPLOAD_BYTES` | `10485760` | File size limit of 10 MiB |
| `MAX_AUDIO_SECONDS` | `300` | Decoded recording duration limit |
| `QUERY_LIMIT_PER_MINUTE` | `20` | Query requests per tenant and user in a PostgreSQL minute window |
| `RETRIEVAL_TOP_K` | `40` | Maximum retrieved candidates |
| `RERANK_TOP_K` | `8` | Reranking shortlist and maximum context source count |
| `CONTEXT_MAX_TOKENS` | `3072` | Context budget measured with the selected embedding tokenizer |
| `MIN_SUPPORTED_CLAIMS` | `1` | Minimum verified claims for a non-refusal answer |
| `MODEL_THREADS` | `2` | Model inference thread setting |
| `MODEL_BREAKER_FAILURES`, `MODEL_BREAKER_COOLDOWN_SECONDS` | `2`, `30` | Model failure threshold and retry cooldown |
| `GRAPH_EXTRACTION`, `GRAPH_RETRIEVAL` | `disabled`, `0` | Independent graph write and read switches |
| `ORDERS_MASKED_COLUMNS` | Empty | Extra comma-separated fields to mask before indexing orders |

Set unique database passwords, a unique Qdrant administrative key, a whitespace-free FalkorDB password, and a random JWT secret of at least 32 bytes for a shared setup. Keep `.env` outside version control. [Complete environment template](../.env.example)

## HTTP reference

Authenticated operations accept `Authorization: Bearer <token>`. Identity contains the authenticated account and tenant. The server reloads effective permissions from PostgreSQL and derives every data scope. Client filters can only narrow that scope.

| Method and path | Access | Contract |
| --- | --- | --- |
| `GET /healthz` | Health endpoint | Returns dependency and model state. HTTP `503` signals dependency failure. |
| `POST /auth/login` | Username and password | JSON input. Returns `access_token` and `token_type`. |
| `GET /auth/me` | Authenticated | Returns user ID, tenant ID, role, clearance, and group IDs. |
| `POST /query` | Authenticated | Accepts `question` and optional `filters`. Returns answer text, verified claims, citations, counts, a degraded flag, and request ID. |
| `GET /documents` | Authenticated | Lists only ready documents visible to the caller. `limit` defaults to 50 and accepts 1–100. `offset` defaults to 0. |
| `POST /ingest` | Uploader or admin | Multipart form. Returns HTTP `202` and `job_id`. |
| `POST /ingest/db` | Tenant admin | Queues an orders sync. Returns HTTP `202` and `job_id`. |
| `GET /ingest/{job_id}` | Original submitter | Returns the file or sync job status with graph status. An unknown or inaccessible job returns `404`. |
| `POST /debug/retrieve` | Tenant admin | Accepts `query` and optional `filters`. Returns authorized hit IDs, retrieval scores, and selected source metadata. |
| `GET /audit` | Tenant admin | Lists recent tenant audit outcomes. Supports `user_id`, timezone-aware `since`, and `limit` from 1–100. |

### Sign in and query from PowerShell

```powershell
$base = 'http://127.0.0.1:8000'
$secret = Read-Host 'Demo password' -AsSecureString
$password = [System.Net.NetworkCredential]::new('', $secret).Password
$login = Invoke-RestMethod -Uri "$base/auth/login" -Method Post -ContentType 'application/json' `
    -Body (@{ username = 'alice'; password = $password } | ConvertTo-Json)
Remove-Variable password, secret
$headers = @{ Authorization = "Bearer $($login.access_token)" }

$body = @{
    question = "What is Sam Rivera's annual salary?"
    filters = @{ document_name = 'hr_salaries.pdf'; modality = 'table' }
} | ConvertTo-Json -Depth 4
Invoke-RestMethod -Uri "$base/query" -Method Post -Headers $headers `
    -ContentType 'application/json' -Body $body
```

The query string accepts up to 2,000 characters. Filters combine exact `document_name` and `modality` with inclusive UTC `date_from` and `date_to` in `YYYY-MM-DD` format. Filterable dates come from initial document registration or order creation. The six modalities are `text`, `table`, `ocr`, `caption`, `audio`, and `db_row`. Re-index legacy documents whose stored chunks lack a source date if they need date filters.

Each verified `claims` entry has `text` and `sources`. Match an inline `[S1]` marker to `citations[].source_id`. A citation includes `source_name`, `doc_id`, `chunk_id`, `source_sha256`, `modality`, `locator`, `snippet`, and `machine_read`. Use `locations` and `bbox_unit` for page geometry, `audio_start` and `audio_end` for seconds, or `row_ref.table` and `row_ref.pk` for database rows. Source IDs are local to a single response. [Query and citation schemas](../src/securerag/api/public.py)

Queries with insufficient supporting evidence return HTTP `200` with the same refusal text for missing and forbidden data. The result has empty `claims` and `citations`. `degraded` can signal a fallback or an unavailable verification component. Invalid credentials return `401`, administrative actions without the required role return `403`, invalid request data returns `422`, and queries that exceed the limit return `429` with `Retry-After: 60`. Use `request_id` to correlate a completed query with its audit entry.

### Upload a file or sync orders

Upload form fields are `file`, integer `classification`, and `allowed_groups` and `allowed_users` as JSON arrays encoded in form strings. At least one grant is required. The uploader's clearance caps the classification. In the UI, sign in as Alice or Dave and open **Upload**. On PowerShell, use the CLI as shown below.

```powershell
$env:INGEST_USERNAME = 'alice'
$env:INGEST_CLASSIFICATION = '3'
$env:INGEST_GROUPS = '["hr"]'
python scripts/ingest_pdf.py path/to/document.pdf
```

The CLI prompts for the password and prints the job ID. Poll `GET /ingest/{job_id}` with the same identity. File job results include `status`, `reason`, `needs_vlm_pages`, and `graph_status`. Structured jobs report `updated_rows` and `deleted_rows` instead of `needs_vlm_pages`.

For structured ingestion, sign in as Dave and run `python scripts/sync_db.py`, or send `{"table":"orders","rule_id":"region_group_map"}` to `POST /ingest/db`. The worker indexes mapped rows for the caller’s tenant, masks `internal_note`, applies any configured extra masks, and reconciles changes and deletions on the next sync. Use a new sync after changing source rows, grants derived from the region map, or masking settings.

## Operations

### Storage and migrations

PostgreSQL stores users, grants, source records, job state, and the protected audit log. Qdrant stores extracted passages, payloads, and vectors. FalkorDB stores derived graph edges. Named volumes persist service data and model caches. Raw uploads use a 256 MiB shared tmpfs spool and are removed after processing. Retain originals outside Racked if you need to re-index them.

Fresh PostgreSQL volumes run the SQL files in [db/init](../db/init). For an older volume, back it up and apply the missing numbered files in order. Use the administrator and database configured for that volume. The example below applies `08-demo-api.sql`.

```sh
docker compose exec -T postgres psql -U securerag -d securerag -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/08-demo-api.sql
```

`docker compose stop` releases runtime resources and keeps containers and named volumes. Normal shutdown is separate from deleting data volumes. Check host disk headroom before rebuilding images or downloading models, especially on Windows where Docker Desktop’s virtual disk may be on C: while the workspace is on another drive.

### Troubleshooting

| Symptom | Check |
| --- | --- |
| API health is OK but queries are degraded | Inspect `models` in `/healthz`. Run `make models` if assets are missing, then recreate the API and worker. |
| Upload is queued or fails | Check `docker compose logs --tail 100 worker`, configured file limits, and the job status as the submitter. |
| `needs_vlm_pages` is populated | Configure a vision profile and re-upload the PDF to process those pages. |
| Audio ingestion fails | Verify the cached folder matches `WHISPER_MODEL` and is mounted through `WHISPER_HOST_DIR`, or verify the selected hosted configuration. |
| Vector results exist but graph results are absent | Check `GRAPH_RETRIEVAL`, the worker extraction setting, and the source’s `graph_status`. Re-index sources after enabling extraction. |
| Documents list correctly but answers are empty | Check the Groq configuration and filter scope. The verifier can also refuse when the selected passages lack support. |
| Audit is inaccessible | Check that the signed-in account has the admin role in that tenant and that migration `08-demo-api.sql` is applied. |

### Verification commands

| Command | Scope and prerequisites |
| --- | --- |
| `make lint` · `make test` | Ruff, mypy, and local pytest checks |
| `make test-pdf` | Fixture generation, demo seed, real PDF ingestion, and retrieval |
| `make test-e2e` · `make test-ui` | Public API flow with a mocked Groq provider and Streamlit session switching |
| `make test-graph` | Live FalkorDB and scoped Qdrant with fixture extraction |
| `make test-leakage` | Full access regression with fixture uploads. Enable vision and provision local Whisper for the complete suite. |
| `make test-eval` | Benchmark the populated demo corpus and write `.cache/evaluation/evaluation.md` |
| `make test-faults` | Stop and restore isolated demo dependencies. Run against a disposable project. |

Use the same Compose files and active model profile during verification. Supply them through the Makefile’s `COMPOSE` argument when needed. The latest full model-enabled evaluation used synthetic fixtures and a reference provider. The patched images were subsequently rebuilt and passed a fresh-data smoke test with model warm-up disabled. Live Groq quality, GPU behavior, the full regression on those rebuilt images, and the remaining dependency review are open. [Evaluation report](evaluation.md) · [Dependency audit](dependency_audit.md) · [Verification history](../PROGRESS.md)
