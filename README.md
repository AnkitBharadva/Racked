<div align="center">
<pre aria-label="Racked">
██████╗    █████╗    ██████╗  ██╗  ██╗  ███████╗  ██████╗&#160;
██╔══██╗  ██╔══██╗  ██╔════╝  ██║ ██╔╝  ██╔════╝  ██╔══██╗
██████╔╝  ███████║  ██║       █████╔╝   █████╗    ██║  ██║
██╔══██╗  ██╔══██║  ██║       ██╔═██╗   ██╔══╝    ██║  ██║
██║  ██║  ██║  ██║  ╚██████╗  ██║  ██╗  ███████╗  ██████╔╝
╚═╝  ╚═╝  ╚═╝  ╚═╝   ╚═════╝  ╚═╝  ╚═╝  ╚══════╝  ╚═════╝&#160;
</pre>
<p><strong>Multimodal search and cited answers with access controls enforced at retrieval.</strong></p>
<p><a href="#quickstart">Quickstart</a> · <a href="docs/demo_script.md">Demo</a> · <a href="docs/technical-guide.md">Technical guide</a> · <a href="docs/evaluation.md">Evaluation</a></p>
</div>

<br>

Racked is a self-hosted retrieval system for PDFs, images, recordings, and selected PostgreSQL records. It searches the sources the signed-in user can access and attaches exact evidence to verified claims. A citation can point to a table on a PDF page, a time range in a recording, or a single database row.

## One question, two access scopes

Ask **“What is Sam Rivera’s annual salary?”** with the synthetic demo data loaded.

| Signed-in account | Result |
| --- | --- |
| **Alice** · HR | **$88,000**, cited to the salary table in `hr_salaries.pdf` with a page and bounding box. |
| **Bob** · Engineering | “I couldn't find that in the documents you have access to.” |

Bob receives the same refusal for a missing source. The demo account switcher clears the previous session’s answers and citations, and the tenant admin can inspect both query outcomes in the audit view. [Demo walkthrough](docs/demo_script.md)

## What Racked indexes

| Input | Processing | Citation |
| --- | --- | --- |
| Native PDF | Docling extracts text and tables | Page and bounding box |
| PNG, JPEG, scanned PDF | Qwen3-VL OCR and captions, with Tesseract cross-checks | Page or image coordinates |
| MP3, WAV, FLAC, Ogg | Whisper transcription with timed segments | Audio start and end |
| PostgreSQL orders | Allowlisted sync with field masking and region grants | Table and primary key |

## How a question becomes an answer

```mermaid
flowchart LR
    UI[Streamlit or API client] --> API[FastAPI]
    API --> Policy[(PostgreSQL identity and policy)]
    API --> Search[SecureRetriever]
    Search --> Signer[Scoped token signer]
    Search --> Proxy[Query-only proxy]
    Proxy --> Qdrant[(Qdrant)]
    API --> Graph[(Optional FalkorDB expansion)]
    Graph --> Search
    Search --> Evidence[Ranked passages and source map]
    Evidence --> Answer[Draft and verify claims]
    Answer --> UI
```

Qdrant enforces short-lived scopes for tenant, clearance, and direct or group grants. Racked applies matching request filters to BGE-M3 hybrid search and to its Nomic fallback. Optional graph expansion checks every traversed edge and rechecks its candidate chunks through Qdrant. The answer service verifies claims against cited passages, then builds citations from the request’s source map. [Architecture](docs/architecture.md) · [Threat model](docs/threat_model.md)

**Stack** · Python, FastAPI, Streamlit, PostgreSQL, Qdrant, FalkorDB, Redis/RQ, ONNX Runtime, Docker Compose

## Quickstart

Use Docker with Compose v2, Python 3.11+, and GNU Make. The core PDF demo runs on CPU. The initial image build and model downloads require internet access and several gigabytes of disk space.

```sh
cp .env.example .env
python -m pip install -e '.[api,dev,models]'
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build --wait
make models
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --force-recreate --wait worker api
make test-pdf
```

On PowerShell, use `Copy-Item .env.example .env` for the first command. The PDF check sets up Qdrant, seeds the demo users, and uploads synthetic fixtures. Open the [Streamlit demo](http://127.0.0.1:8501) or [OpenAPI reference](http://127.0.0.1:8000/docs). Set `GROQ_API_KEY` in `.env` before starting the services to generate answers through Groq. With an empty key, you can still inspect the document lists and run the automated answer demo with `make test-e2e`, which uses a mocked provider.

The default Compose file keeps service ports private. The development override exposes the UI and API only on loopback and enables the demo switcher. Use the example credentials with synthetic data. [PowerShell and Compose equivalents, model setup, and migrations](docs/technical-guide.md)

## Verification

| Check | Result |
| --- | --- |
| Labelled retrieval | **11/11 recall@5** across four embedding and reranking modes |
| API access regression | **510 requests** across six demo identities passed |
| Post-outage log scan | **4,583 lines** checked with zero fixture markers or credentials flagged |
| Dependency faults | Local vision, Qdrant, and FalkorDB outages exercised; Groq outage mocked |

The evaluation uses synthetic data and a reference provider. The rebuilt API, worker, and frontend passed a fresh-stack smoke test with model warm-up disabled. A full model-enabled rerun on those images, live Groq, GPU inference, and the remaining worker dependency review are open verification items. [Evaluation](docs/evaluation.md) · [Verification history](PROGRESS.md) · [Dependency audit](docs/dependency_audit.md)

## Documentation

| Guide | Use it to |
| --- | --- |
| [Technical guide](docs/technical-guide.md) | Run the stack, call the API, configure models, and troubleshoot jobs |
| [Architecture](docs/architecture.md) | Trace service boundaries, access scopes, ingestion, retrieval, and claim verification |
| [Demo walkthrough](docs/demo_script.md) | Reproduce the HR and engineering access-control demo |
| [Threat model](docs/threat_model.md) | Review assumptions, access invariants, and deployment limits |
| [Evaluation](docs/evaluation.md) | Inspect retrieval, citation, OCR, ASR, and latency measurements |
