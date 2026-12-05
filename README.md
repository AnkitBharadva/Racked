<div align="center">
<pre>
██████╗    █████╗    ██████╗  ██╗  ██╗  ███████╗  ██████╗&#160;
██╔══██╗  ██╔══██╗  ██╔════╝  ██║ ██╔╝  ██╔════╝  ██╔══██╗
██████╔╝  ███████║  ██║       █████╔╝   █████╗    ██║  ██║
██╔══██╗  ██╔══██║  ██║       ██╔═██╗   ██╔══╝    ██║  ██║
██║  ██║  ██║  ██║  ╚██████╗  ██║  ██╗  ███████╗  ██████╔╝
╚═╝  ╚═╝  ╚═╝  ╚═╝   ╚═════╝  ╚═╝  ╚═╝  ╚══════╝  ╚═════╝&#160;
</pre>
</div>

<br>

Racked is a self-hosted document retrieval system with access control enforced in Qdrant. It extracts text and tables from PDFs, indexes them with local embedding models, and restricts retrieval by tenant, clearance, group membership, and direct user grants.

Retrieved chunks include the source filename, content hash, page number, and bounding boxes, so callers can locate the original passage or table.

## Features

- **Scoped retrieval.** Qdrant applies short-lived, read-only JWT scopes to each query. The retrieval service also sends matching filters in the request body.
- **Background PDF ingestion.** FastAPI queues jobs for an RQ worker. Docling extracts text and Markdown tables with page geometry. Re-uploading the same PDF replaces its existing chunks. A memory-backed spool holds the original during processing.
- **Local models with fallback.** BGE-M3 produces dense and sparse embeddings. Nomic fallback queries use the same access checks. If reranking fails, Racked preserves the retrieval order and marks the result as degraded.

**Current milestone:** Phase 4 delivers PDF ingestion and secure retrieval. Image OCR, audio transcription, structured records, graph retrieval, and cited answers are planned. [Build roadmap](prompt-1.md)

## Quickstart

**Requirements:** Docker with Compose v2, Python 3.11+, and GNU Make for the shortcuts below. The default stack runs on CPU. The first model download requires internet access and several gigabytes of disk space.

From the repository root:

```sh
cp .env.example .env
python -m pip install -e '.[api,dev,models]'

# Start the services, prepare Qdrant, and create demo accounts.
make up
make setup-vectors
make seed

# Download model weights into the shared Docker volume and warm them.
make models
docker compose up -d --force-recreate --wait worker api
```

The example credentials are intended for local demos. Configure unique database passwords, a Qdrant API key, a whitespace-free FalkorDB password, and a random JWT secret of at least 32 bytes for a shared setup. [Environment reference](.env.example)

On PowerShell, use `Copy-Item .env.example .env` in place of `cp`. If GNU Make is unavailable, use these Compose commands in place of the corresponding Make targets:

| Make target | Compose equivalent |
| --- | --- |
| `make up` | `docker compose up --build --wait` |
| `make setup-vectors` | `docker compose exec -T worker python -m securerag.vectorstore.setup` |
| `make seed` | `docker compose run --rm seed` |
| `make models` | `docker compose run --rm --no-deps api python -m securerag.embeddings.assets` |

### Try the PDF demo

```sh
make test-pdf
```

The demo generates and uploads synthetic handbook, salary, and engineering PDFs. Alice can retrieve the salary table, Bob can retrieve the engineering notes, and both can see the shared handbook. The suite also checks tenant isolation, duplicate uploads, malformed files, and image-only pages.

### Upload your own PDF

Enable the development override to reach the API from your host. It binds the API and Streamlit placeholder to loopback. The data services stay on Docker’s internal networks.

```sh
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --wait
```

Open the [interactive API docs](http://127.0.0.1:8000/docs) or use the CLI:

```sh
INGEST_USERNAME=alice INGEST_CLASSIFICATION=3 INGEST_GROUPS='["hr"]' \
  make ingest f=path/to/document.pdf
```

The CLI prompts for a password. For Alice, use the `DEMO_PASSWORD` configured in `.env`. Grants can target groups through `INGEST_GROUPS` or individual users through `INGEST_USERS`, both JSON arrays. In PowerShell, set those values through `$env:INGEST_USERNAME`, `$env:INGEST_CLASSIFICATION`, and `$env:INGEST_GROUPS`, then run `python scripts/ingest_pdf.py path/to/document.pdf`.

| Endpoint | Purpose |
| --- | --- |
| `GET /healthz` | Check dependencies, model warm-up, and circuit-breaker state |
| `POST /auth/login` | Exchange a username and password for a bearer token |
| `POST /ingest` | Upload a PDF with a classification and access grants |
| `GET /ingest/{job_id}` | Check the upload’s status as its original submitter |

The default PDF limits are 10 MiB, 100 pages, and 160 chunks. The worker fetches and caches Docling’s layout and table models on first use. Pages deferred for OCR appear in `needs_vlm_pages`.

## Architecture

```mermaid
flowchart LR
    Client --> API[FastAPI]
    API --> Postgres[(PostgreSQL)]
    API --> Queue[RQ / Redis]
    API --> Spool[Temporary upload spool]
    Queue --> Worker[Ingestion worker]
    Spool --> Worker
    Worker --> Qdrant[(Qdrant)]
    Caller[Internal retrieval caller] --> Retriever[SecureRetriever]
    Retriever --> Signer[Scoped JWT signer]
    Signer --> Postgres
    Retriever --> Proxy[Query-only proxy]
    Proxy --> Qdrant
```

PostgreSQL stores tenant identities, permissions, and job status. The worker parses, embeds, and writes chunks. `SecureRetriever` uses verified user context to search Qdrant. FalkorDB is provisioned for the graph phase. [Architecture details](docs/architecture.md)

## Development

```sh
make lint          # Ruff and mypy
make test          # Unit and integration tests
make test-leakage  # Synthetic vector and real PDF access-control checks
make logs s=worker
```

The leakage suite checks six demo identities against 100 synthetic vector points and real PDF uploads. It exercises primary and fallback embeddings with and without reranking. It also checks Qdrant’s JWT scopes with request-body filters removed. Run the suite on a demo environment because it seeds accounts and indexes fixtures. Use `make down` to stop the services. [Verification history](PROGRESS.md)

<details>
<summary>Upgrading a database created in an earlier phase</summary>

Keep the existing volume and apply the migrations you are missing in order. Docker runs them automatically for a fresh PostgreSQL volume. Substitute your configured database name and administrator if they differ from `securerag`.

```sh
docker compose exec -T postgres psql -U securerag -d securerag -f /docker-entrypoint-initdb.d/01-identity.sql
docker compose exec -T postgres psql -U securerag -d securerag -f /docker-entrypoint-initdb.d/02-pdf-ingestion.sql
```

</details>

## Project notes

- [Security invariants](agent.md)
- [Architecture decisions](DECISIONS.md)
