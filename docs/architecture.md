# Architecture

```mermaid
flowchart LR
    Frontend --> API
    API --> Redis
    Worker --> Redis
    API --> Postgres
    API --> Qdrant
    API --> FalkorDB
    Worker --> Postgres
    Worker --> Qdrant
    Worker --> FalkorDB
    Worker --> VLM
    API --> Groq
    Worker --> Groq
```

The diagram shows the planned data paths. In Phase 0 the API exposes health
status, the worker listens for jobs, and the frontend shows a placeholder.
The API probes Qdrant readiness and checks TCP connectivity to FalkorDB,
Postgres, and Redis. Compose separately checks those services with their
native probes. The VLM is optional.

An internal Docker network contains the data services and VLM. The API and
worker have separate routes for future external API calls. The frontend
shares the API's application network. The default Compose file publishes
no ports.

## Identity and policy

Phase 1 adds tenant-scoped users, group membership, document grants, and an
audit table in Postgres. The API uses the non-superuser `rag_api` role for
policy reads and future audit inserts. The separate `rag_ingest` role has
document and grant write permissions. The one-shot demo seed service uses
database initialization credentials for creating the demo identities.

The login endpoint verifies an Argon2 password hash and issues a signed JWT.
Protected routes verify the token, then reload groups and clearance from
Postgres to build a frozen user context. Qdrant and Cypher adapters currently
derive from the same visibility policy. Graph retrieval wiring belongs to
Phase 9.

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

## Embeddings and reranking

Document embedding generates BGE-M3 dense and sparse vectors and a Nomic
dense vector before returning a batch for indexing. Queries select the
named vector that matches the model which produced it. An open primary
circuit routes queries to Nomic. A failed reranker keeps the authorized
retrieval order and flags the results as degraded. The models load from an
explicitly provisioned local volume and use a 512-token input limit.

## PDF ingestion

The upload endpoint authenticates tenant uploaders and admins, verifies grants
and clearance, and registers an RQ job. PostgreSQL records a canonical
document per tenant and SHA-256 plus an individual status row per upload.
The worker locks the document while it prepares the replacement and writes
the new Qdrant points. Point IDs are stable by document and chunk position.
The PDF itself lives in a shared memory-backed spool until preprocessing is
complete. Docling keeps source page and top-left bounding boxes, and the
HybridChunker keeps table Markdown. Scanned pages are flagged for Phase 5.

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
