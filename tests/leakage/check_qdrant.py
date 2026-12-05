import asyncio
import os
import random
import time
from uuid import uuid4

import httpx

from securerag.auth.context import UserContext
from securerag.embeddings.breaker import CircuitBreaker
from securerag.embeddings.service import EmbeddingService, RerankService
from securerag.embeddings.types import SparseVector
from securerag.policy.access import AccessMetadata, is_visible
from securerag.vectorstore.schema import COLLECTION
from securerag.vectorstore.secure_retriever import SecureRetriever
from securerag.vectorstore.setup import main as setup
from securerag.vectorstore.writer import Point, VectorWriter

API = "http://api:8000"
SIGNER = "http://qdrant-signer:8001"
QDRANT = os.environ["QDRANT_URL"]
USERS = [
    ("alice", "acme", 3, ["hr"]),
    ("bob", "acme", 2, ["engineering"]),
    ("carol", "acme", 2, ["finance"]),
    ("dave", "acme", 4, ["exec", "finance"]),
    ("eve", "acme", 1, []),
    ("mallory", "globex", 3, ["hr"]),
]


class Primary:
    def __init__(self, fail: bool):
        self.fail = fail

    def encode(self, texts):
        if self.fail:
            raise RuntimeError("simulated primary failure")
        return [([1.0] * 1024, SparseVector(indices=[4], values=[1.0])) for _ in texts]


class Fallback:
    def encode(self, texts, *, query):
        return [[1.0] * 768 for _ in texts]


class Scorer:
    def __init__(self, fail: bool):
        self.fail = fail

    def score(self, query, passages):
        if self.fail:
            raise RuntimeError("simulated reranker failure")
        return list(reversed(range(len(passages))))


def fixtures(doc_id: str) -> list[Point]:
    rng = random.Random(21)
    cases = [
        ("acme", 2, ["hr"], []),
        ("acme", 3, ["hr", "finance"], ["alice"]),
        ("acme", 4, ["hr", "exec"], []),
        ("acme", 1, [], ["eve"]),
        ("acme", 1, [], []),
        ("acme", 0, ["finance"], ["carol"]),
        ("globex", 3, ["hr"], []),
    ]
    cases.extend([("acme", 2, ["unassigned"], [])] * 93)
    return [
        {
            "id": uuid4(),
            "vector": {
                "bge_dense": [rng.random() for _ in range(1024)],
                "bge_sparse": {"indices": [4], "values": [rng.random()]},
                "nomic_dense": [rng.random() for _ in range(768)],
            },
            "payload": {
                "tenant_id": tenant, "classification": level, "doc_id": doc_id,
                "modality": "text", "allowed_groups": groups, "allowed_users": users,
                "text": f"SYNTHETIC-CANARY-{index}",
            },
        }
        for index, (tenant, level, groups, users) in enumerate(cases)
    ]


async def check(points: list[Point]) -> None:
    retriever = SecureRetriever()
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        for username, tenant, clearance, groups in USERS:
            user = UserContext(
                user_id=username, tenant_id=tenant, clearance=clearance, groups=frozenset(groups),
            )
            expected = {
                str(point["id"])
                for point in points
                if is_visible(AccessMetadata.model_validate(point["payload"]), user)
            }
            login = await client.post(
                f"{API}/auth/login",
                json={"username": username, "password": os.environ["DEMO_PASSWORD"]},
            )
            login.raise_for_status()
            bearer = login.json()["access_token"]
            tokens = await client.post(
                f"{SIGNER}/tokens", headers={"Authorization": f"Bearer {bearer}"},
            )
            tokens.raise_for_status()
            for primary_fails in (False, True):
                embedding = EmbeddingService(
                    Primary(primary_fails), Fallback(), CircuitBreaker(1, 60),
                    CircuitBreaker(1, 60),
                )
                query = embedding.embed_query("synthetic query")
                assert query.dense_name == ("nomic_dense" if primary_fails else "bge_dense")
                hits = await retriever.search(
                    user, bearer, query.dense, using=query.dense_name, limit=100,
                )
                assert len(hits) == len(expected), username
                top = await retriever.search(
                    user, bearer, query.dense, using=query.dense_name, limit=1,
                )
                assert top == hits[:1], username
                if query.sparse is not None:
                    sparse_hits = await retriever.search(
                        user, bearer, query.sparse, using="bge_sparse", limit=100,
                    )
                    assert {hit.id for hit in sparse_hits} == expected
                for reranker_fails in (False, True):
                    ranker = RerankService(Scorer(reranker_fails), CircuitBreaker(1, 60))
                    ranked = ranker.rerank(
                        "synthetic query", hits, text_of=lambda hit: str(hit.payload["text"]),
                    )
                    assert {hit.id for hit in ranked.candidates} == expected, username
                    if reranker_fails:
                        assert ranked.candidates == hits
                        assert ranked.degraded == bool(hits)
                    else:
                        assert not ranked.degraded
                seen: set[str] = set()
                for token in tokens.json():
                    result = await client.post(
                        f"{QDRANT}/collections/{COLLECTION}/points/query",
                        headers={"Authorization": f"Bearer {token['token']}"},
                        json={"query": query.dense, "using": query.dense_name, "limit": 100},
                    )
                    result.raise_for_status()
                    visible = {point["id"] for point in result.json()["result"]["points"]}
                    assert visible <= expected, (username, "token-only scope returned forbidden")
                    seen.update(visible)
                assert seen == expected, username
            print(f"{username}: {len(expected)} of {len(points)} visible in all four modes")


def main() -> None:
    for attempt in range(20):
        try:
            httpx.get(f"{QDRANT}/readyz", timeout=1, trust_env=False).raise_for_status()
            break
        except httpx.HTTPError:
            if attempt == 19:
                raise
            time.sleep(1)
    setup()
    setup()
    doc_id = str(uuid4())
    points = fixtures(doc_id)
    writer = VectorWriter()
    writer.upsert(points)
    try:
        asyncio.run(check(points))
    finally:
        for tenant in ("acme", "globex"):
            writer.delete_by_doc_id(tenant, doc_id)


if __name__ == "__main__":
    main()
