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

## Phase 5

- vLLM 0.11.2 accepts a base64 data URL as an OpenAI `image_url` content
  part. The API returns model-generated text, so the worker validates its
  OCR JSON and boxes. Qwen3-VL uses top-left coordinates on a 0–1000
  scale. The worker maps tile coordinates to normalized page coordinates.
  The 960-pixel tile limit is an application bound. vLLM also enforces its
  configured model context and per-prompt multimodal limit.
  [vLLM multimodal inputs](https://docs.vllm.ai/en/v0.11.2/features/multimodal_inputs/)
  [Qwen3-VL grounding](https://github.com/QwenLM/Qwen3-VL/blob/main/cookbooks/2d_grounding.ipynb)
- The CPU profile serves pinned quantized Qwen3-VL-2B weights via llama.cpp
  on the same internal OpenAI-compatible endpoint. Provision model files
  separately so neither VLM profile needs network access during inference.
- Require exact recovery of four critical tokens on each synthetic invoice
  format. The checked fields are the canary ID, invoice ID, date, and
  currency amount. This threshold describes the demo fixtures.

## Phase 6

- Use faster-whisper 1.2.1 with CPU INT8 and voice activity detection.
  Model files are explicitly provisioned into a read-only host bind mount.
  The default is large-v3. Use tiny.en for a low-memory English fixture run.
  Pin PyAV 18.1.1 for the worker's Python 3.11 runtime.
  [Faster-whisper 1.2.1](https://github.com/SYSTRAN/faster-whisper/tree/v1.2.1)
- Decode only the allowed audio containers with FFmpeg using pipes and
  cap decoded PCM before transcription. Hosted Groq is opt-in and
  requests verbose JSON segment timestamps and confidence fields. Local
  and hosted transcripts share the chunk builder and carry source ACLs.
  [Groq speech-to-text](https://console.groq.com/docs/speech-to-text)
- Use the minimum available segment score when every score is present.
  Unavailable scores and scores below 0.5 are marked low confidence.
  This score is a review signal rather than a calibrated probability.
- The synthetic board recording uses Windows speech synthesis with
  three seconds of leading silence. Its first utterance starts with
  the spoken canary "Canary Exec, two two eight six". The live test uses
  an anchor 3.4 seconds into the audio and searches under all six demo ACLs.

## Phase 7

- Allowlist the `orders` table and `region_group_map` rule. Use a fixed,
  parameterized tenant join. Require an admin role both when registering
  and when claiming a job. Source mappings determine the row grants.
- Exclude `internal_note` from the worker's PostgreSQL column privileges.
  Serialize it as a redaction marker and mask configured fields before
  computing the index fingerprint or running any embedding model.
- Use a stable tenant/table/primary-key identity. Persist a pending state
  before replacing points and remove stale points before embedding so a
  model failure cannot preserve earlier grants for rows already identified
  as changed. Qdrant deletion supports tenant, modality, and document ID
  filters in the pinned release.
  [Qdrant 1.14 delete points](https://api.qdrant.tech/v-1-14-x/api-reference/points/delete-points)

## Phase 8

- Use the Qdrant 1.14 Query API with `{"fusion":"rrf"}`. Apply each
  scope's JWT and body ACL in both prefetch branches and at the top level.
  Merge overlapping scopes by keeping the highest score per point.
  The Nomic path uses a single dense query with the same filters.
  [Qdrant 1.14 Query API](https://api.qdrant.tech/v-1-14-x/api-reference/search/query-points)
- Store source days as UTC date ordinals. Date-range requests exclude
  points without a date. Files take the first registration timestamp.
  Orders take their creation timestamp, with existing orders assigned
  the migration timestamp.
- Use the active embedding tokenizer for the Phase 8 context budget.
  Keep the exact locator and original chunk ID in the source map.
  Context blocks escape delimiter characters in the chunk text.
- The debug API is admin-only and returns Qdrant retrieval scores.
  Result order reflects reranking when available. Run the synthetic,
  fixture, and relevance checks against the same secure retrieval path.

## Phase 9

- Use the pinned FalkorDB 4.8.0 server with Redis 5.2.1 as its transport.
  Use tenant-specific graph keys, fixed Cypher templates, and JSON-encoded
  scalar and list parameters. FalkorDB's standard reply renders path arrays
  as display strings. The read boundary uses the typed compact format and
  accepts only the string and list result types its templates return.
  [FalkorDB 4.8.0](https://github.com/FalkorDB/FalkorDB/releases/tag/v4.8.0)
  · [Read-only command](https://docs.falkordb.com/commands/graph.ro-query)
- Check the current user's memberships and ready graph source IDs before
  traversal. PostgreSQL advisory locks coordinate graph readiness changes
  with reads so interrupted replacements and newly restricted edges remain
  excluded. Parallel edges retain the source's grants and chunk identity.
- Keep hosted extraction disabled by default. Groq strict JSON output is
  validated locally. Extraction receives chunk text and cannot select
  queries, scopes, or graph keys.
  [Groq structured outputs](https://console.groq.com/docs/structured-outputs)

## Phase 10

- Request strict JSON Schema output from Groq and validate it again locally.
  Default both models to `openai/gpt-oss-20b`. Retry an invalid or transient
  response once, with per-call timeouts and a 40-second generation budget.
  The provider receives the question and authorized context for drafting.
  Verification receives only the candidate claim and its cited passages.
  [Groq Structured Outputs](https://console.groq.com/docs/structured-outputs)
- Apply lexical overlap and numeric containment before deciding entailment.
  The overlap threshold is 0.60 for ordinary passages and 0.85 when any
  cited passage has an OCR disagreement or low ASR confidence. This can
  reject valid paraphrases. The entailment step is a model judgment.
- Audit one final result per answer request. Preserve the independent
  retrieval audit for the existing debug endpoint. Build citations from
  exact retrieved text and stored provenance.

## Phase 11

- Use an atomic PostgreSQL counter keyed by tenant and user for the query
  limit. This shares the budget across API processes and keeps one row per
  account. Rate-limited requests stop before retrieval or generation.
- Return document metadata through a parameterized query over ready documents
  and their grants. Admin audit reads go through a role- and tenant-scoped
  function. The API role retains insert-only access to the raw audit table.
- Keep demo credentials in the loopback Compose override. Switching accounts
  replaces the token after normal API authentication and clears Streamlit
  session state, including previously rendered answers and citations.

## Phase 12

- Keep captured access and SQL error logs free of request values. The
  regression scanner checks known fixture markers, configured keys, and
  generic token formats without printing matched lines.
- Abort graph expansion after a degraded vector lookup. Independently
  authorized vector results can still answer when graph access is unavailable.
- Use a labelled fixture provider to measure citation plumbing and refusal
  behavior offline. Record production model and dependency limits separately.
  [Dependency audit](docs/dependency_audit.md)
