# Architecture

Racked separates source ingestion from query serving. PostgreSQL holds identity and policy, while Qdrant stores the searchable passages. Optional FalkorDB traversal can nominate passages for retrieval. The answer service checks each claim against the passages selected for that request. For setup and endpoint contracts, see the [technical guide](technical-guide.md).

```mermaid
flowchart LR
    Frontend[Streamlit] --> API[FastAPI]
    API --> Postgres[(PostgreSQL)]
    API --> Queue[(Redis queue)]
    API --> Spool[Upload spool]
    Queue --> Worker[RQ worker]
    Spool --> Worker
    Worker --> Postgres
    Worker --> Qdrant[(Qdrant)]
    Worker --> FalkorDB[(FalkorDB)]
    Worker --> Vision[Optional local vision]
    Worker -. Optional hosted extraction .-> Groq[Groq]
    API --> Signer[Token signer]
    Signer --> Postgres
    API --> Proxy[Query-only proxy]
    Proxy --> Qdrant
    API -. Optional traversal .-> FalkorDB
    API -. Draft and verify .-> Groq
```

| Service | Responsibility | Boundary |
| --- | --- | --- |
| `api` | Authentication, upload registration, query execution, audit, and profile endpoints | Uses `rag_api` and scoped Qdrant tokens |
| `worker` | Parse, embed, index, replace sources, and update job state | Uses `rag_ingest` and direct Qdrant writes |
| `qdrant-signer` | Revalidate the signed-in account and issue scoped read tokens | Holds the Qdrant signing key on the internal network |
| `qdrant-query` | Forward readiness and collection query traffic | Connects the internal services to the isolated Qdrant network |
| `frontend` | Search, citations, document listing, upload, and audit views | Calls the API using the current session token |
| `vlm` or `vlm-fallback` | OCR and caption inference for scans and images | Optional local endpoint on the internal network |

The API probes Qdrant readiness through the proxy and checks connectivity to FalkorDB, PostgreSQL, and Redis. Compose also checks the services through native probes. Model health is reported separately from dependency reachability.

The API and frontend share the `app` network. The worker uses `worker_egress` for model artifacts and hosted calls when configured. Data services are isolated on internal networks. The default Compose file publishes no ports. The development override binds the API and UI to loopback. [Compose services](../docker-compose.yml)

## Identity and policy

PostgreSQL stores tenant-scoped users, group membership, document grants, and
audit events. The API uses the non-superuser `rag_api` role for policy reads
and audit inserts. The separate `rag_ingest` role has
document and grant write permissions. The one-shot demo seed service uses
database initialization credentials for creating the demo identities.

The login endpoint verifies an Argon2 password hash and issues a signed JWT.
Protected routes verify the token, then reload groups and clearance from
PostgreSQL to build a frozen user context. The vector store, graph, and document
listing enforce the same visibility rule.

```text
same tenant
AND source classification <= user clearance
AND (a direct user grant OR at least one matching group grant)
```

| Stored data | Purpose |
| --- | --- |
| `tenants`, `users`, `groups`, `memberships` | Current identity and membership |
| `documents`, `document_acl` | Registered sources and document grants |
| `ingest_jobs`, `db_sync_jobs`, `orders_index_state` | Job state and structured sync reconciliation |
| `region_group_map`, `orders` | Allowlisted structured input and derived grants |
| `graph_sources` | Per-source graph write readiness |
| `audit_log`, `query_windows` | Tenant audit history and rate-limit state |

## Secure vector retrieval

The internal worker-side signer verifies the original login token and issues
short-lived read-only Qdrant tokens. Each scope covers a single tenant,
clearance interval, and group or direct user grant. SecureRetriever submits
the matching body filter for each token, merges authorized results, and
deduplicates by point ID. A request fails closed if a scope changes or a
branch fails. The query API container has no Qdrant admin key.
The raw Qdrant service lives on a separate internal network. The query proxy
forwards readiness and the collection query endpoint, and passes only the
bearer authorization required for queries. The worker connects to Qdrant
directly for collection setup and writes.

Classification is indexed as aligned power-of-two interval labels. A user's
clearance range is decomposed into disjoint intervals, and each interval is
paired with a grant principal. This represents the clearance range and
direct-or-group union using the exact payload matches that the Qdrant token
scope uses. A clearance of 3, for example, can cover levels 0 through 3 with
one interval per granted principal. [Scope implementation](../src/securerag/policy/qdrant.py)

## Embeddings and reranking

Document embedding generates BGE-M3 dense and sparse vectors and a Nomic
dense vector before returning a batch for indexing. Queries select the
named vector that matches the model which produced it. An open primary
circuit routes queries to Nomic. A failed reranker keeps the authorized
retrieval order and flags the results as degraded. The models load from an
explicitly provisioned local volume and use a 512-token input limit.

The `chunks` collection stores named vectors `bge_dense` (1,024 dimensions),
`bge_sparse` (sparse), and `nomic_dense` (768 dimensions). Payload indexes
cover tenant, classification, classification intervals, user and group grants,
document and chunk IDs, modality, source name, and source date. [Collection setup](../src/securerag/vectorstore/setup.py)

## Document ingestion

The upload endpoint authenticates tenant uploaders and admins, verifies grants
and clearance, and registers an RQ job. PostgreSQL records a canonical
document per tenant and SHA-256 plus an individual status row per upload.
The worker locks the document while it prepares the replacement and writes
the new Qdrant points. Point IDs are stable by document and chunk position.
The raw upload lives in a shared memory-backed spool until preprocessing is
complete. Docling keeps source page and top-left bounding boxes, and the
HybridChunker keeps table Markdown. With vision enabled, PDFium renders
scanned PDF pages and the worker passes them through the same image pipeline
as PNG and JPEG uploads. The worker tiles large images for OCR, captions
the complete image at thumbnail size, and compares OCR blocks against
Tesseract. OCR and captions carry the source ACL, normalized page
coordinates, and a machine-read marker. With vision disabled, scan pages
remain listed in the job status for later OCR.

FFmpeg decodes audio to bounded 16 kHz mono PCM in memory. Faster-whisper
uses voice activity detection and returns timed segments. The worker groups
segments into windows of up to about 55 seconds with up to five seconds
of overlap when segment boundaries permit. It also limits each window to 448
tokens under both configured embedding tokenizers, including the Nomic
document prefix. A single overlong segment splits at text boundaries and its
pieces retain the segment's time range. Audio uses second offsets and
a `mm:ss-mm:ss` citation locator. The confidence value is the lowest
segment score in the chunk, computed as `exp(avg_logprob) × (1 − no_speech_prob)`
with positive log probabilities capped at zero. Scores below 0.5 and
missing scores are flagged. Speaker is null. The hosted backend sends the
decoded recording to Groq only when explicitly selected.

Structured sync accepts the allowlisted orders table and region rule from
an authenticated tenant admin. The worker reads a tenant-scoped join of
orders and region grants. Unmapped rows are excluded. PostgreSQL denies
the worker access to `internal_note`, and the index contains a redaction
marker. Optional masks are applied before embedding. A stricter per-column
design could use separate chunks with independently derived grants.

Structured row IDs stay stable across re-syncs. PostgreSQL tracks a hash
of each masked row and its derived ACL. The worker serializes syncs for
each tenant, removes changed and deleted points before embedding
replacements, then records successful batches. Pending fingerprints tell
the next sync to reconcile an interrupted write. A completed sync reflects
the source snapshot it read. Changes after that snapshot are picked up by
the next sync.

## Hybrid retrieval and context

The retriever issues one scoped Qdrant Query API request per authorised
scope. BGE-M3 dense and lexical branches use reciprocal rank fusion.
Nomic fallback uses dense search. The same ACL and optional metadata
conditions apply to both paths, including each fusion prefetch. The
retriever validates the returned ACL and metadata before merging duplicate
point IDs across scopes.

The reranker scores a bounded shortlist and preserves the retrieval
order if it fails. Context selection prioritises distinct modalities and
documents, deduplicates similar passages, and uses the selected embedding
tokenizer to enforce a budget. A per-request source map records page
boxes, audio offsets, or row identifiers for each selected chunk.
Retrieved text is JSON-escaped inside explicit untrusted-data delimiters.
The debug endpoint returns IDs, scores, and source locations. Retrieval
also writes an audit record containing the authenticated identity, query,
retrieved IDs, and degraded flag.

## Secure entity graph

FalkorDB uses a separate graph key for each tenant. Fixed queries check the
tenant, clearance, principal grants, and source readiness on every edge,
including intermediate hops. Multiple chunks can support the same relation
with different grants. Entity names surface only through a visible edge.

The worker marks affected graph sources pending before changing their
vector points. A source becomes visible to graph reads after its edges
finish writing. A failed graph write leaves the vector result available
and the graph source hidden. Retrieval turns graph matches into chunk ID
candidates, refetches them through Qdrant, and merges eligible results
before reranking. Hosted extraction is opt-in and sends chunk text to Groq.

`MENTIONS` links chunks to entities, `REFERS_TO` links database rows to
entities, and `RELATED` stores relations identified in individual chunks.
Queries are fixed templates. A graph outage omits graph evidence while
authorized vector results can still be used. A failed vector lookup supplies
no seed results to graph expansion. [Query templates](../src/securerag/graph/queries)

## Grounded generation

`AnswerService` uses the same authenticated retrieval path as debug retrieval.
The context builder keeps the exact text and provenance for each selected source
ID. The answer model sees the bounded context and has no tool access.

Claims with missing citation IDs or insufficient lexical overlap are discarded.
Numbers must appear in the cited evidence. OCR disagreements and low-confidence
ASR raise the overlap threshold. A separate entailment request receives only
the claim and its cited passages. The service builds citations from its own
source map and inserts an audit row with the final claim count, including zero
for refusals. Debug retrieval continues to audit independently.

The verifier uses a lexical coverage threshold of 0.60, or 0.85 when any cited
passage is low confidence. Numeric values in the claim must appear in the
cited passages. The entailment step is a model judgment over that evidence.
The service bounds the drafting and verification stage to 40 seconds and
returns a uniform refusal when too few claims survive. [Verifier implementation](../src/securerag/generation/verifier.py)

## Public API and demo session

Every query resolves the signed-in user from the current policy store, reserves
a per-user request slot in PostgreSQL, and runs the grounded answer service.
The response request ID matches its audit row. The document list applies the
tenant, clearance, and direct-or-group grant predicate in SQL. Admin audit reads
use a function that checks role and tenant before returning rows. API responses
carry `Cache-Control: no-store`.

The Streamlit server calls the API using a token held in the current session.
Demo switching and sign-out clear that session. The demo control signs in with
fixture credentials supplied by the local Compose override. Changes to the
current profile also clear previously displayed answers. Citation text is
rendered as plain text.

## Verification boundaries

`make test-redteam` runs bounded access regressions against the populated demo
corpus and scans Compose logs for synthetic markers and credentials.
`make test-eval` checks collection payload index metadata and writes the
retrieval, grounding, and latency report to `.cache/evaluation/evaluation.md`.
Dense search on the small demo corpus is exact. Index installation and passing
selective queries do not show which optimizer plan would be used at scale.
[Qdrant payload indexing](https://qdrant.tech/documentation/manage-data/indexing/)

`make test-faults` stops and restores the local vision, vector, and graph
services one at a time. Provider failures use a mock transport. A failed vector
query supplies no seed data to graph expansion. A graph outage leaves authorized
vector retrieval available while graph-derived evidence is omitted.

## Invariants

1. I1. Qdrant and FalkorDB reads go through their respective secure retrieval modules. Worker-only writers handle writes.
2. I2. Reads require a verified `UserContext`.
3. I3. Missing and empty ACLs deny access.
4. I4. The LLM sees authorized context only. Database queries are predefined and parameterized.
5. I5. Every returned claim must have supporting citations from the current request.
6. I6. Raw uploads are temporary and are removed after processing.
7. I7. Forbidden and missing data produce indistinguishable responses.
8. I8. Graph edges carry source ACLs and remain distinct per source. Entities surface through visible edges.
9. I9. Degraded retrieval paths apply the same filters.
10. I10. Secrets are supplied through environment variables.
11. I11. Every query is audited.
12. I12. Retrieved text is untrusted data. The LLM has no retrieval tools.
13. I13. Caching is disabled by default. Any semantic or answer cache includes an ACL fingerprint.

See [agent.md](../agent.md) for the full invariant definitions.
