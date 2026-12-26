# Threat model

## Assets and trust boundaries

Racked handles uploaded documents and recordings, extracted text and vectors,
graph relationships, tenant membership, account credentials, and audit records.
The browser and uploaded content are untrusted. FastAPI authenticates users
against PostgreSQL. Qdrant and FalkorDB are isolated on internal networks. The
write-capable worker processes raw files on a bounded, memory-backed spool.
Qdrant's signing service holds its administrative key. The query process uses
short-lived scoped tokens through a query-only proxy.

A signed-in user may target a different account's documents, attempt to
broaden filters, or supply content that asks the model to disclose other data.
An unauthenticated caller may probe validation errors, guess document names,
or try to exhaust resources. Dependency outages can cut off checks or search
results. Operators and service credentials have broader access than end users.

## Invariant review

| Invariant | Verification and control |
| --- | --- |
| I1 | Architecture tests restrict vector and graph reads to their gateways and imports of content writers to workers. The vector setup CLI can inspect schema as a worker operation. |
| I2 | Both gateways require `UserContext`. The API resolves it from a signed token and the current PostgreSQL identity. |
| I3 | Missing permissions deny access. Qdrant and graph tests exercise both granted and denied principals. |
| I4 | Groq only receives the question and authorized context. Verification receives the claim and cited text. Filters and Cypher come from server code. |
| I5 | Drafts have typed citations. Only supported claims render, and the service builds citations from its own source map. |
| I6 | The worker removes uploads on success or failure. Tests check spool cleanup and absence of partial points. |
| I7 | Missing and forbidden content produce the same refusal. Validation errors omit submitted values. Timing can still vary. |
| I8 | Each graph relationship stores its source ACL. The live tests cover restricted intermediate edges, parallel sources, and revocation. |
| I9 | Primary and fallback embeddings pass the same access checks with reranking enabled or disabled. |
| I10 | Credentials come from environment configuration. Log scans check credential formats, configured secrets, and synthetic markers. |
| I11 | Accepted queries record the user, question, chunk IDs, claim count, degraded flag, and timestamp. Tenant admins can read audit results through a scoped SQL function. |
| I12 | Sources are encoded as data and the generator has no tools. Test fixtures exercise injected instructions and forged citation IDs. |
| I13 | Responses use `Cache-Control: no-store`. The UI clears account-specific history on switch and sign-out. |

## Operational limits

- Groq sees authorized text and the user's question when hosted answering is
  configured. Local vision and Whisper process raw images and audio. Hosted
  ingestion options send the configured input to Groq.
- The API intentionally stores full questions in the protected audit table.
  PostgreSQL, Redis, Qdrant and FalkorDB volumes need operator-controlled access.
  SQL error logging is terse and request access logging is disabled for the API
  and token signer. RQ, model, and database logs still require protected storage.
- The regression corpus measures behavior against synthetic fixtures. It cannot
  establish that any hosted model always follows its instructions or certifies
  factual claims. A provider can produce a plausible but wrong entailment result.
- Timing, resource contention, operator access, and compromised dependencies
  are outside the fixture-based non-disclosure claim. Large-corpus performance,
  GPU behavior, and hosted answer quality need separate validation.
- Run the dependency outage checks on a disposable demo project. The script
  temporarily stops local services and restores them after each probe.

[PostgreSQL logging settings](https://www.postgresql.org/docs/16/runtime-config-logging.html)
