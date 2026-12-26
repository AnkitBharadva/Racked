import asyncio
import os
from unittest.mock import patch
from uuid import uuid4

import httpx
from check_pdf import USERS, token_for
from psycopg import connect

from securerag.auth.context import UserContext
from securerag.graph.extraction import Extraction
from securerag.graph.secure_graph import SecureGraph
from securerag.graph.writer import GraphWriter
from securerag.retrieval.graph_expansion import expand_graph
from securerag.vectorstore.secure_retriever import SecureRetriever
from securerag.vectorstore.writer import VectorWriter
from securerag.worker.graph_jobs import complete_graph, mark_graph
from securerag.worker.store import connect_ingest

A, B, C, D = "phase nine atlas", "phase nine beacon", "phase nine canyon", "phase nine delta"
HIDDEN, FOREIGN = "phase nine hidden", "phase nine foreign"


def fixture(tenant, a, b, groups, users=(), level=2):
    point = uuid4()
    body = {
        "tenant_id": tenant, "classification": level, "allowed_groups": groups,
        "allowed_users": list(users), "doc_id": str(uuid4()), "chunk_id": str(point),
        "source_name": "graph_fixture", "modality": "text", "text": f"{a} reaches {b}",
        "source_sha256": "c" * 64, "page": 1, "bbox": [0, 0, 10, 10],
    }
    extracted = Extraction.model_validate({
        "entities": [{"type": "place", "name": name} for name in (a, b)],
        "relations": [{"subject": a, "predicate": "reaches", "object": b}],
    })
    return {"id": point, "payload": body, "vector": {"bge_dense": [1.0] * 1024}}, extracted


def membership(source, statement):
    with source.transaction():
        source.execute(statement)


async def verify(tokens, source, payloads):
    contexts = {
        name: UserContext(user_id=name, tenant_id=tenant, clearance=level, groups=frozenset(groups))
        for name, tenant, level, groups in USERS
    }
    graph, retriever = SecureGraph(), SecureRetriever()
    carol, bob, mallory = (contexts[name] for name in ("carol", "bob", "mallory"))
    public, private, middle, tail, secret, foreign = (
        item["chunk_id"] for item in payloads
    )
    assert await graph.link_query(bob, HIDDEN) == await graph.link_query(bob, "absent entity") == []
    assert await graph.link_query(carol, HIDDEN) == [HIDDEN]
    assert await graph.entities_for_chunks(bob, [secret]) == []
    edges = await graph.paths(bob, A, B, 1)
    assert edges == [([A, B], [public])], edges
    privileged = await graph.paths(carol, A, B, 1)
    assert {chunk for _, ids in privileged for chunk in ids} == {public, private}
    assert await graph.paths(bob, A, D, 3) == await graph.paths(bob, A, "absent", 3) == []
    paths = await graph.paths(carol, A, D, 3)
    assert len(paths) == 2 and all(nodes == [A, B, C, D] for nodes, _ in paths), paths
    assert {middle, tail} <= {cid for _, ids in paths for cid in ids}
    assert await graph.neighbours(mallory, FOREIGN, 1) == [([FOREIGN, A], [foreign])]
    assert await graph.link_query(carol, FOREIGN) == []
    assert [hit.payload["chunk_id"] for hit in (
        await retriever.chunks(bob, tokens["bob"], [public, private])
    ).hits] == [public]
    expanded = await expand_graph(carol, tokens["carol"], A, [], retriever, None, 8)
    assert expanded and {hit.payload["chunk_id"] for hit in expanded} <= {public, private, middle}
    assert await expand_graph(bob, tokens["bob"], HIDDEN, [], retriever, None, 8) == []

    membership(source, """
        DELETE FROM memberships WHERE tenant_id='acme' AND user_id='carol' AND group_id='finance'
    """)
    try:
        assert await graph.paths(carol, A, D, 3) == []
        assert await graph.link_query(carol, HIDDEN) == []
    finally:
        membership(source, """
            INSERT INTO memberships VALUES ('acme','carol','finance') ON CONFLICT DO NOTHING
        """)
    assert await graph.paths(carol, A, D, 3) == paths


def main():
    acme = ["alice", "bob", "carol", "dave", "eve"]
    fixtures = [
        fixture("acme", A, B, [], acme, level=1), fixture("acme", A, B, ["finance"]),
        fixture("acme", B, C, ["finance"]), fixture("acme", C, D, [], acme, level=1),
        fixture("acme", HIDDEN, C, ["finance"]), fixture("globex", FOREIGN, A, ["hr"]),
    ]
    with httpx.Client(base_url="http://api:8000", timeout=10, trust_env=False) as client, connect(
        host="postgres", dbname=os.environ["POSTGRES_DB"], user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"], connect_timeout=5,
    ) as source, connect_ingest() as index:
        tokens = {name: token_for(client, name) for name, *_ in USERS}
        assert source.execute(
            "SELECT 1 FROM memberships WHERE tenant_id='acme' AND user_id='carol' "
            "AND group_id='finance'",
        ).fetchone()
        source.commit()
        try:
            for point, extracted in fixtures:
                payload = point["payload"]
                tenant, doc = payload["tenant_id"], payload["doc_id"]
                VectorWriter().upsert([point])
                mark_graph(index, tenant, [doc], "pending")
                with patch("securerag.worker.graph_jobs.extract", return_value=extracted):
                    assert complete_graph(index, tenant, [doc], [payload]) == "ready"
                    if payload["chunk_id"] == fixtures[0][0]["payload"]["chunk_id"]:
                        GraphWriter(tenant).add(payload, extracted)
            payloads = [point["payload"] for point, _ in fixtures]
            asyncio.run(verify(tokens, source, payloads))
            stale = payloads[2]
            mark_graph(index, "acme", [stale["doc_id"]], "pending")
            with patch("securerag.worker.graph_jobs.extract", side_effect=ValueError("bad output")):
                assert complete_graph(index, "acme", [stale["doc_id"]], [stale]) == "failed"
            carol = UserContext(
                user_id="carol", tenant_id="acme", clearance=2, groups=frozenset({"finance"}),
            )
            assert asyncio.run(SecureGraph().paths(carol, A, D, 3)) == []
            assert asyncio.run(SecureRetriever().chunks(
                carol, tokens["carol"], [stale["chunk_id"]],
            )).hits
        finally:
            for point, _ in fixtures:
                payload = point["payload"]
                tenant, doc = payload["tenant_id"], payload["doc_id"]
                mark_graph(index, tenant, [doc], "disabled")
                GraphWriter(tenant).delete(doc)
                VectorWriter().delete_by_doc_id(tenant, doc)
    print("Graph ACLs, parallel sources, revocation, tenant isolation and vector refetch passed.")


if __name__ == "__main__":
    main()
