# Racked demo

Complete the [local setup](technical-guide.md#local-setup), including the
embedding model download. Use the synthetic fixtures and demo accounts on a
local stack. Set `GROQ_API_KEY`
in `.env` for the hosted answer demonstration. Groq receives the question and
authorized context. The automated checks replace the hosted transport.

```sh
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --wait
make setup-vectors
make seed
make test-pdf
```

Existing PostgreSQL volumes need the [Phase 11 migration](technical-guide.md#storage-and-migrations)
before serving queries. The API docs are at [localhost:8000/docs](http://localhost:8000/docs)
and the demo UI is at [localhost:8501](http://localhost:8501).

1. Switch to **alice**. In **Search**, ask `What is Sam Rivera's annual salary?`
   The answer should cite `hr_salaries.pdf`. Open the citation and look for
   `$88,000`, the page, and its bounding box. **Documents** lists the salary PDF.
2. Switch to **bob**. Check that Alice's chat, citation, and upload controls are
   cleared. Ask the same question. The response should read `I couldn't find
   that in the documents you have access to.` **Documents** omits the salary PDF.
3. Switch to **dave**. Open **Audit** and filter by `alice`, then `bob`. Find both
   salary questions and compare their recorded claim counts. Dave's admin role
   grants audit access for the Acme tenant.

To verify with synthetic provider responses, run:

```sh
make test-e2e
make test-ui
```

## Verify database boundaries

With your Compose project running, `make test-leakage` verifies that the scoped
Qdrant JWT alone restricts results, including requests with the application
filter omitted. The query proxy exposes the query route and readiness check.

To check the PostgreSQL app role on the demo database, run the following using
your configured database administrator and database name:

```sh
docker compose exec -T postgres psql -U securerag -d securerag \
  -c "SELECT has_table_privilege('rag_api','public.orders','SELECT') AS raw_orders, has_table_privilege('rag_api','public.audit_log','SELECT') AS raw_audit;"
```

Both columns should be false. The application uses authorized vector retrieval
for indexed orders and the tenant-scoped audit function for audit results.
