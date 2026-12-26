import asyncio
import os

import httpx
from check_pdf import USERS, await_job, token_for
from psycopg import connect

from securerag.auth.context import UserContext
from securerag.vectorstore.schema import COLLECTION
from securerag.vectorstore.secure_retriever import SecureRetriever

REQUEST = {"table": "orders", "rule_id": "region_group_map"}
BASELINE = {"alice": {"91"}, "bob": {"89"}, "carol": {"88"}, "dave": {"88"}}
CHANGED = {"alice": {"91"}, "bob": {"88"}}
QUERY = {"query": [1.0] * 1024, "using": "bge_dense", "limit": 100, "with_payload": True}


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def sync(client, token):
    response = client.post("/ingest/db", headers=headers(token), json=REQUEST)
    job = await_job(client, token, response, "ready")
    return job, client.get(f"/ingest/{job}", headers=headers(token)).json()


def assert_rows(payloads, expected):
    rows = {}
    for payload in payloads:
        if payload["modality"] != "db_row":
            continue
        assert "CANARY-ORD-GLOBEX" not in payload["text"]
        pk = payload["row_ref"]["pk"]
        if pk not in {"88", "89", "90", "91"}:
            continue
        assert payload["row_ref"] == {"table": "orders", "pk": pk}
        assert payload["citation_locator"] == f"orders[id={pk}]"
        assert payload["text"].startswith(f"orders[id={pk}]:")
        assert f'"CANARY-ORD-{pk}"' in payload["text"]
        assert "internal_note=[REDACTED]" in payload["text"]
        assert "MASK-ORD-" not in str(payload)
        assert pk not in rows
        rows[pk] = payload["chunk_id"]
    assert rows.keys() == expected, rows
    return rows


async def matrix(tokens, expected):
    async with httpx.AsyncClient(timeout=10, trust_env=False) as http:
        indexed = {}
        for name, tenant, clearance, groups in USERS:
            token = tokens[name]
            context = UserContext(
                user_id=name, tenant_id=tenant, clearance=clearance, groups=frozenset(groups),
            )
            hits = await SecureRetriever().search(
                context, token, QUERY["query"], using="bge_dense", limit=100,
            )
            indexed[name] = assert_rows([hit.payload for hit in hits], expected.get(name, set()))
            signed = await http.post("http://qdrant-signer:8001/tokens", headers=headers(token))
            signed.raise_for_status()
            raw_hits = {}
            for scope in signed.json():
                response = await http.post(
                    f"{os.environ['QDRANT_URL']}/collections/{COLLECTION}/points/query",
                    headers=headers(scope["token"]), json=QUERY,
                )
                response.raise_for_status()
                raw_hits.update(
                    (hit["id"], hit["payload"]) for hit in response.json()["result"]["points"]
                )
            assert assert_rows(raw_hits.values(), expected.get(name, set())) == indexed[name]
    return indexed


def main():
    with httpx.Client(base_url="http://api:8000", timeout=10, trust_env=False) as client, connect(
        host="postgres", dbname=os.environ["POSTGRES_DB"], user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"], connect_timeout=5,
    ) as source:
        tokens = {name: token_for(client, name) for name, *_ in USERS}
        admin = tokens["dave"]
        denied = client.post("/ingest/db", headers=headers(tokens["alice"]), json=REQUEST)
        assert denied.status_code == 403
        assert client.post(
            "/ingest/db", headers=headers(admin), json={**REQUEST, "allowed_groups": ["finance"]},
        ).status_code == 422
        assert client.post(
            "/ingest/db", headers=headers(admin), json={**REQUEST, "table": "users"},
        ).status_code == 422
        job, _ = sync(client, admin)
        denied = client.get(f"/ingest/{job}", headers=headers(tokens["carol"]))
        assert denied.status_code == 404 and denied.json() == {"detail": "Job not found"}
        baseline = asyncio.run(matrix(tokens, BASELINE))
        _, unchanged = sync(client, admin)
        assert unchanged["updated_rows"] == unchanged["deleted_rows"] == 0

        with source.transaction():
            moved = source.execute(
                """UPDATE orders SET region = 'engineering'
                   WHERE tenant_id = 'acme' AND id = 88
                     AND canary = 'CANARY-ORD-88' AND region = 'finance'
                   RETURNING id""",
            ).fetchone()
            deleted = source.execute(
                """DELETE FROM orders WHERE tenant_id = 'acme' AND id = 89
                   AND canary = 'CANARY-ORD-89' AND region = 'engineering'
                   RETURNING tenant_id, id, customer, region, amount, status, canary,
                             internal_note, created_at""",
            ).fetchone()
            assert moved and deleted, "Expected unmodified demo orders 88 and 89"
        try:
            _, changed = sync(client, admin)
            assert changed["updated_rows"] == 1 and changed["deleted_rows"] == 1
            after = asyncio.run(matrix(tokens, CHANGED))
            assert after["bob"]["88"] == baseline["carol"]["88"]
            assert after["alice"] == baseline["alice"]
        finally:
            with source.transaction():
                source.execute(
                    """UPDATE orders SET region = 'finance'
                       WHERE tenant_id = 'acme' AND id = 88
                         AND canary = 'CANARY-ORD-88' AND region = 'engineering'""",
                )
                source.execute(
                    """INSERT INTO orders (tenant_id, id, customer, region, amount, status,
                       canary, internal_note, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT DO NOTHING""",
                    deleted,
                )
            sync(client, admin)
        assert asyncio.run(matrix(tokens, BASELINE)) == baseline
    print("Row masking, citations, roles, revocation, deletion, and JWT-only ACLs passed.")


if __name__ == "__main__":
    main()
