# Progress

## Phase 0 — Scaffold

Implemented the package layout, Compose stack, non-root application images,
service health checks, Make targets, CI, and documentation.

- `docker compose --env-file .env.example up --build --wait` exited successfully.
  All seven default services were healthy and had no published host ports.
- An in-container request to `GET /healthz` returned HTTP 200 with all four
  dependencies ready.
- The Make lint and test recipes passed on Windows using `mingw32-make`.
  Ruff and mypy passed, and both unit smoke cases passed.
- Compose validation passed for the default file and the development override
  with the GPU profile enabled. The GPU service was not started.
- This folder has no Git metadata, so no commit was created.

## Phase 1 — Identity and policy

- Added the transactional Postgres schema, the non-superuser API and ingest
  roles, Argon2 password verification, and HS256 login. Verified that fresh
  Postgres initializes the schema and that the existing Phase 0 database
  can be upgraded in place.
- Ran the demo seed twice. The database contained two tenants and six users.
  All six logins succeeded, Eve's live context had no groups, and wrong
  passwords and unknown usernames produced the same 401 response.
- Verified that the API role can read policy and insert audit records, the
  ingest role can write documents, and neither receives the other's checked
  privileges.
- Ruff, strict mypy, and all 11 unit tests passed. The tests cover expired
  and forged tokens, database-sourced authorization, and the visibility rule.
- All seven default services were healthy after the migration. Qdrant
  authorization and retrieval leakage tests are Phase 2 work.

## Phase 2 — Secure vector store

- Added the `chunks` collection setup, named dense and sparse vectors,
  payload indexes, worker writes, worker-side JWT signing, and SecureRetriever.
- Enabled JWT RBAC on Qdrant 1.14.1. Isolated the raw endpoint and
  verified that the API has no Qdrant admin key or direct network path.
  The query proxy accepted a scoped query and blocked other routes and
  methods, including the endpoint identified in the upstream advisory.
- Ran setup twice against an isolated Qdrant instance. The live leakage
  matrix passed for all six demo users and 100 synthetic points, including
  direct grants, missing grants, cross-tenant data, and 1% visibility.
  Qdrant returned only authorized results with the request filter removed.
- Ruff, strict mypy, and all 17 unit tests passed, including the
  architecture checks and the scope-equivalence property test. All nine
  default services were healthy.

## Phase 3 — Embeddings and reranking

- Added BGE-M3 dense and lexical vectors, Nomic document and query
  prefixes, BGE reranking, and configurable circuit breakers with one
  half-open probe. Document batches require both embedding backends.
- Downloaded the pinned public ONNX files using HF CLI and staged them
  in the shared Compose volume. Real inference verified both dense
  dimensions, sparse weights, and reranking of a matching passage ahead
  of an unrelated one.
- All nine default Compose services were healthy. The live API reported
  all three models warmed with closed circuits under the pinned CPU runtime.
- The live Qdrant suite verified all four primary/fallback and
  reranker-success/failure combinations across six users and 100
  synthetic points. Token-only checks passed for BGE and Nomic. The
  reranker kept retrieval order and marked simulated failures degraded.
- Ruff, strict mypy, and all 22 unit tests passed.

## Phase 4 — PDF ingestion

- Added authenticated multipart PDF uploads, uploader/admin roles,
  private job status, JSON-serialized RQ jobs, and a shared tmpfs upload
  spool. Verified the migration both on an existing database and at
  first startup on a disposable fresh volume.
- Docling and HybridChunker indexed the public, HR, and engineering
  fixtures with page and bounding-box provenance. The HR salary table
  retained its Markdown and remained restricted to the authorized user.
- The real-PDF suite verified the six-user canary matrix, stable chunk
  IDs and counts after re-upload, a uniform status lookup denial, cleanup
  for successful and malformed uploads, and scanned-page deferral.
- The full synthetic and real-PDF leakage target passed. Ruff, strict
  mypy, and all 25 unit tests passed. All nine default services were healthy.
