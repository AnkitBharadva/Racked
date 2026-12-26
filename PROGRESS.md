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

## Phase 5 — Image and scanned PDF ingestion

- Added PNG and JPEG upload support, scanned-PDF OCR, and image captions.
  Machine-read chunks inherit upload grants and include normalized page
  geometry. Tesseract cross-checks OCR blocks independently.
- Ran the parser on Windows with quantized Qwen3-VL 2B and Tesseract.
  The PNG and raster-only PDF each recovered all four critical tokens
  with zero extra numeric tokens. The PDF had two flagged OCR blocks.
  The chart received a caption that identified the three bars.
- Applied the migration twice in a disposable PostgreSQL instance and
  verified duplicate registration, clearance, uploader roles, and
  tenant-local grants. The migration also applied on the existing Compose
  database. The worker regression test exercises spool
  cleanup and verifies zero index writes when the vision request fails.
- Indexed 14 real OCR and caption chunks in a disposable native Qdrant
  1.14.1 instance using the production ingestion writer and embeddings.
  The six-user retrieval matrix passed with fixture identities supplied
  to the signer. With application filters removed,
  the two authorized finance users each saw all three fixtures. Four
  other demo identities, one under-cleared finance user, and one finance
  user from another tenant each saw zero.
- Validated Compose configuration for the default, GPU, and CPU stacks.
  Ruff, strict mypy, and 30 local tests passed. After restarting WSL,
  Docker rebuilt the API and worker and pulled the pinned CPU vision
  image. The worker image had truncated files in its unpacked filesystem.
  Checking and reloading the saved archive restored the imports.
- All nine core Compose services reported healthy, and the 100-point
  synthetic leakage suite passed for all six identities in four modes.
  Docker lost its connection during the real PDF stage. A run with a
  loopback Windows vision endpoint and the API model warm-up skipped
  hit the same interruption. The dedicated image runner also lost its
  Docker connection, and Windows reported paging-file exhaustion during
  that run.
- In a guarded Compose run, the CPU vision container loaded its weights
  from a read-only D: mount. Real API uploads of the PNG invoice and the
  scanned PDF completed through RQ and the production embedding writer.
  The six-user retrieval matrix passed for both invoices, the spool
  was empty, and each format recovered all four critical tokens.
  The Docker disk stayed at 38.75 GiB. The guard stopped the run at
  5.95 GiB free on C: after Windows expanded its paging file.
- Completed the chart check, the vision outage check, and the full
  `make test-leakage` suite with containerized Qwen3-VL 2B. The outage
  upload failed cleanly with an empty spool and no partial points. The
  previously indexed fixtures stayed searchable. The full run passed
  the synthetic, native PDF, scanned PDF, image, and chart checks.
  It reused the built images, mounted the vision files read-only from D:,
  and skipped startup model warm-up for the API and worker while using
  real worker embeddings during ingestion. C: stayed at or above
  9.73 GiB free. GPU inference remains unverified.

## Phase 6 — Audio ingestion

- Added bounded FFmpeg decoding, offline-by-default CPU Whisper, and an
  opt-in Groq backend. Audio chunks carry second offsets, a citation
  locator, and a confidence flag under the same source ACL as PDFs.
- Added a synthesized exec-only board recording. The live audio test
  recovered the spoken canary from 2.77–9.58 seconds, generated a
  `00:02-00:10` citation, and returned it to Dave alone. A malformed
  audio upload failed with an empty spool and no Qdrant points.
- Applied the audio migration on the existing PostgreSQL volume. The
  live test used `tiny.en` cached on D: and a thin validation image
  derived from the existing worker with the added audio dependencies.
  Windows stayed above 9.1 GiB free during the dedicated audio test.
- The full `make test-leakage` run passed with local audio and vision
  enabled, including the synthetic, PDF, image, and audio stages. C:
  stayed at or above 7.20 GiB free. Groq request handling was verified
  with a mock, and the large-v3 weights were left for a separate run.

## Phase 7 — Structured orders

- Added the admin-only orders sync and CLI. Each row receives a stable
  identity, an `orders[id=…]` citation, and a tenant-local region grant.
  The worker masks configured fields before embedding and cannot read
  the private notes column.
- Verified the migration on the existing database and in a disposable
  fresh PostgreSQL instance. Reapplying it preserved legacy rows and
  verified the API and worker source-table privileges.
- The live structured suite passed all six account checks with and
  without application filters. It verified that changing region revoked
  the old grant, deleting an order removed its points, an orphan-group
  row stayed hidden, and an unchanged sync made zero writes.
- The full `make test-leakage` suite passed for synthetic vectors,
  PDFs, images, audio, and structured rows. The live test reused the
  Phase 6 images with the current source mounted read-only. C: stayed
  at or above 7.23 GiB free during the full run.

## Phase 8 — Hybrid retrieval

- Added scoped BGE dense and lexical fusion, Nomic fallback, exact
  metadata filters, and reranking. Filter checks run before fusion and
  again on returned points. Added an admin-only debug endpoint and
  query auditing.
- The context builder kept stable source IDs, exact page, audio, and
  row locators, and isolated injection text inside escaped data blocks.
  Added UTC source dates to file ingestion and order sync.
- The live retrieval suite passed the six-user canary matrix for BGE and
  Nomic with and without reranking. Metadata filters did not widen access.
  The labelled fixture set measured recall@5 of 11/11 using real models.
- The full `make test-leakage` suite passed for synthetic vectors, PDFs,
  images, audio, structured rows, and hybrid retrieval. PostgreSQL
  contained the expected audit records for all six identities. The run
  reused the existing images and cached models, paused vision after the
  image checks, and stayed at or above 6.69 GiB free on C:.

## Phase 9 — Graph retrieval

- Added per-chunk graph relationships and fixed FalkorDB queries that check
  tenant, clearance, current grants, and source readiness on every hop.
  Retrieval checks nominated chunks again through the scoped Qdrant path
  before reranking.
- Added opt-in Groq entity and relation extraction for ingested content.
  Graph status is tracked separately so an extraction failure can leave the
  vector index available. Verification used synthetic extraction results.
- Applied the graph migration to the live PostgreSQL volume. The live
  `make test-graph` run passed with FalkorDB and Qdrant. It covered a
  restricted middle edge, parallel public and private sources, membership
  revocation, tenant isolation, and failure isolation from the vector index.
- All 45 local tests passed, along with Ruff and mypy.
- The full `make test-leakage` suite passed on December 9, 2026, with
  graph retrieval enabled in the API. It covered synthetic vectors, native
  and scanned PDFs, images, audio, structured rows, hybrid retrieval, and
  graph access controls. The retrieval fixtures scored recall@5 of 11/11.
  The run reused existing images and cached models. C: stayed at or above
  26.49 GiB free. The Phase 9 verification gate is satisfied.

## Phase 10 — Grounded generation

- Added an internal answer service that takes the authenticated retrieval
  context, requests a strict JSON draft, and checks each claim against its
  cited passages. Low-confidence OCR and ASR require stronger lexical
  overlap before the entailment check.
- Responses render verified claims with inline source IDs and exact
  citations. They include claim and citation counts, a degraded flag, and
  identical refusal text for unavailable information. PostgreSQL records
  the final claim count for each query.
- The leakage fixture combines a PDF table with an executive audio
  recording. Tests cover exact locators, unsupported and injected claims,
  and forbidden requests across primary and fallback modes. The provider
  transport is mocked, so the suite sends no fixture data to Groq.
- `make lint`, `make test` (52 passed), and the full `make test-leakage`
  suite passed. The suite checked 612 forbidden questions across four
  retrieval modes. PostgreSQL recorded the expected 32 tagged outcomes,
  including claims and refusals. An offline wheel build included the
  answer prompt.
- Live verification reused the existing Compose images and cached models.
  C: stayed at or above 25.60 GiB free during the suite. Hosted generation
  remains unverified because the environment has no Groq API key.

## Phase 11 — Public API and demo UI

- Added the query, document list, profile, and admin audit endpoints. Query
  responses include a request ID that links to the audit row. PostgreSQL
  enforces an atomic per-user request limit across API processes.
- Replaced the Streamlit placeholder with sign-in, search, citation details,
  document browsing, upload status, and a filtered audit view. The local
  demo account switcher clears prior answers and citations on each switch.
- Verified the Phase 11 migration on the existing database and a fresh
  PostgreSQL instance. The API role can execute the scoped audit function
  while direct audit table reads remain denied.
- `make lint`, `make test` (54 passed), `make test-ui`, and the full
  `make test-leakage` suite passed. The six-account API check verified
  Alice's cited salary answer, Bob's identical refusal for missing and
  forbidden data, tenant-scoped audit access, and rate limiting. The live
  UI showed different document lists for Alice and Bob.
- The API answer tests used mocked Groq responses. The Compose run reused
  cached images and models, and C: stayed at or above 28.38 GiB free.

## Phase 12 — Hardening and evaluation

- Disabled API and signer access logging, tightened SQL error logging, and
  suppressed graph expansion after a degraded vector lookup. The complete
  leakage suite passed from fresh Compose data volumes with cached images
  and read-only workspace sources. The added matrix passed 510 requests
  across six demo identities. The log scanner flagged zero of 4,196 lines.
- `make lint`, `make test` (55 tests), `make test-ui`, and `make test-eval`
  passed. All four retrieval modes reached 11/11 recall@5. The reference
  provider yielded five supported citations and two correct abstentions
  per mode. The report also records OCR, ASR, latency, and the selective
  lookup results. Qdrant metadata showed all ten expected payload indexes.
- `make test-faults` passed with local vision, Qdrant, and FalkorDB stopped
  individually and restored. Failed vision ingestion left no partial points.
  A Qdrant outage yielded uniform refusals. A FalkorDB outage yielded no graph
  evidence while vector access remained scoped. The mocked Groq outage used
  the bounded retry and returned a uniform refusal. The post-outage scan
  flagged zero of 4,583 log lines.
- C: stayed at or above 27.04 GiB free during the guarded suites. The
  clean-volume boot reused existing images and models, so a full image
  rebuild and hosted Groq execution remain unverified. The evaluation report
  was committed locally as `f4e138c`. [Dependency audit](docs/dependency_audit.md)

### Release follow-up

- Patched the API and frontend libraries and refreshed runtime packaging
  tools. Rebuilt the API, worker, and frontend images. All three passed
  `pip check` and cleared the original findings in the Python rescan.
- All 55 local tests passed against the patched API libraries. An isolated
  stack booted from fresh data volumes with model warm-up disabled.
  It passed the six-identity vector checks, graph ACL tests, Streamlit
  session-switch test, and log scan.
- C: had about 13 GiB free after rebuilding, so verification stopped after
  the lightweight tests. The worker's upstream PyTorch advisories, native
  package audit, full model-enabled regression, and live Groq verification
  remain open. [Dependency audit](docs/dependency_audit.md)
