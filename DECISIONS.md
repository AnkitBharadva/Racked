# Decisions

## Phase 0

- Keep Qdrant, FalkorDB, PostgreSQL, and Redis on an internal network.
  Publish only the API and frontend, on loopback, via the development override.
- Use Qdrant's unauthenticated readiness endpoint for health checks. The API
  receives no Qdrant admin key for its health probe. Scoped JWT authorization
  and the retrieval import guard are Phase 2 deliverables.
  [Qdrant v1.14.1 REST authentication configuration](https://github.com/qdrant/qdrant/blob/v1.14.1/src/actix/mod.rs)
- Keep the optional GPU VLM on the internal network and provision its model
  cache before startup. The CPU or hosted fallback belongs to Phase 5.
- Keep the API health endpoint limited to service status. Compose uses native
  readiness probes for Redis, FalkorDB, and PostgreSQL. The API checks its
  connectivity to those services alongside Qdrant readiness.

## Phase 1

- Accept only configured HS256 tokens with a required expiration, tenant,
  subject, issuer, and audience. Load groups and clearance from Postgres on
  each authenticated request.
  [PyJWT API reference](https://pyjwt.readthedocs.io/en/stable/api.html)
- Use tenant-qualified foreign keys for memberships and ACL grants. Use
  globally unique login usernames so the login contract can remain username
  and password.
- Keep database initialization credentials out of the running API container.
  The explicitly invoked seed profile receives them to create demo identities.

## Phase 2 preflight

- Qdrant v1.14.1 models a JWT collection payload constraint as a map from
  paths to scalar strings, integers, or booleans. It requires collection
  entries to be unique within a token. This claim cannot directly express
  the policy's clearance range and group-or-user disjunction in one entry.
  [JWT collection constraint](https://github.com/qdrant/qdrant/blob/v1.14.1/lib/storage/src/rbac/mod.rs)
  [Scalar claim types](https://github.com/qdrant/qdrant/blob/v1.14.1/lib/segment/src/types.rs)
- The v1.14 REST API supports named dense and sparse vectors. The Query API
  supports named-vector selection, request filters, prefetch, and RRF. The
  field index endpoint supports the payload index configuration, including
  keyword tenant indexing introduced before this version.
  [Collection configuration](https://api.qdrant.tech/v-1-14-x/api-reference/collections/create-collection)
  [Query points](https://api.qdrant.tech/v-1-14-x/api-reference/search/query-points)
  [Field indexes](https://api.qdrant.tech/v-1-14-x/api-reference/indexes/create-field-index)
  [Tenant indexing](https://qdrant.tech/documentation/manage-data/multitenancy/)
- Approved design. Use multiple exact-match, short-lived token
  scopes per retrieval request. Each Qdrant query must enforce its branch
  through both the token and the body filter. Merge authorized results and
  test token-only enforcement for every branch. Keep the admin signing key
  in the worker boundary.
- Docker Hub does not publish the advisory's 1.15.6 tag, and Qdrant removed
  JWT payload constraints in 1.16. Keep the original 1.14.1 pin for the local
  Compose stack. Isolate its raw interface on a backend network accessible
  only to the trusted worker and a proxy. The proxy serves only readiness and
  the exact Query API route, excludes other authentication headers, and never
  exposes the logger endpoint. Run Qdrant with a read-only root filesystem.
  [Qdrant security advisory](https://github.com/qdrant/qdrant/security/advisories/GHSA-f632-vm87-2m2f)
  [JWT payload-filter removal](https://github.com/orgs/qdrant/discussions/7987)
- Cover the allowed clearance range with disjoint binary intervals over the
  nonnegative PostgreSQL integer range. Each point records its containing
  intervals. Each token matches one tenant, one interval, and one group or
  direct user. The signer revalidates the login token and reloads policy before
  minting scopes. The retriever requires an exact scope match and fails closed
  if any branch errors. Exact per-branch ranking provides a deterministic
  starting point for filtered retrieval.

## Phase 3

- Use pinned CPU ONNX artifacts and local tokenizers. The tested
  ONNX Community BGE-M3 graph exposed only token embeddings, so use the
  aapot export that includes the learned dense and lexical heads. Use
  Nomic's quantized ONNX artifact and a quantized BGE reranker export.
  [BGE-M3 export](https://huggingface.co/aapot/bge-m3-onnx)
  [Nomic model](https://huggingface.co/nomic-ai/nomic-embed-text-v1.5)
  [BGE reranker export](https://huggingface.co/onnx-community/bge-reranker-v2-m3-ONNX)
- Provision weights explicitly into a shared named volume. API warm-up
  runs in the background and reports per-model state through health.
  Worker warm-up runs before RQ starts, outside the worker's forked job
  process. Each process loads models lazily from the local volume.
- Require both embedding models for ingestion. Query fallback selects the
  Nomic named vector and goes through the same SecureRetriever. A reranker
  circuit failure keeps the retrieval order.

## Phase 4

- Use a shared tmpfs spool for multipart uploads and RQ job handoff. Queue
  arguments contain only job and document IDs. The worker removes the PDF
  as soon as preparation completes and cleans up on failures.
- Keep document and grant writes in the worker. A restricted PostgreSQL
  function validates upload roles, classification, and tenant grants before
  creating the queued job. Job status is scoped to the submitting tenant
  and user. Tenant and source digest determine the document ID.
- Serialize replacement with a per-document advisory lock. Prepare all
  vectors before changing the live index, then delete the old points and
  upsert the new batch. Handle index failures with compensating deletion
  and a failed status.
- Run Docling 2.156.0 with native PDF text and table structure. Use
  HybridChunker with Markdown table serialization and normalize bounding
  boxes to top-left coordinates. Defer pages with fewer than eight native
  alphanumeric characters to Phase 5.
  [Docling pipeline options](https://github.com/docling-project/docling/blob/v2.156.0/docling/datamodel/pipeline_options.py)
  [HybridChunker](https://github.com/docling-project/docling-core/blob/v2.109.0/docling_core/transforms/chunker/hybrid_chunker.py)
