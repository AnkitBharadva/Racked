"""Compare document embedding inputs in a disposable, seeded Compose stack."""

import asyncio
import json
import os
from contextlib import contextmanager
from statistics import mean
from unittest.mock import patch
from uuid import uuid4

import httpx
from check_pdf import token_for

from securerag.auth.context import UserContext
from securerag.embeddings.service import ModelServices
from securerag.retrieval.service import RetrievalService
from securerag.vectorstore.writer import VectorWriter

CASES = (
    ("Travel / Rail reimbursement", "Keep the original receipt and submit within 14 days.",
     "When do I file the reimbursement for my train ticket?"),
    ("Travel / Hotel reimbursement", "Keep the original receipt and submit within 21 days.",
     "When do I have to claim lodging costs after my trip?"),
    ("Facilities / Night access", "Contact the security desk before entering after 9 pm.",
     "Who must I call if I need to get in late at night?"),
    ("Facilities / Guest access", "Contact the reception desk before admitting a visitor.",
     "Who handles approval to bring a guest into the office?"),
    ("Incident response / Credential theft", "Revoke the affected account sessions immediately.",
     "What should we do first after someone steals a login?"),
    ("Incident response / Service degradation",
     "Page the platform team and append a status update.",
     "Who gets paged when the platform gets slow?"),
    ("Billing / Tax corrections", "Use form TX-447 and attach the original payment record.",
     "Which form adjusts a mistake in the tax amount?"),
    ("Billing / Duplicate payments", "Use form PM-744 and attach the original payment record.",
     "What paperwork is needed if we paid twice?"),
    ("Warehouse E / Refrigerated storage", "The maximum holding time is six hours.",
     "How long may cold goods stay at the east warehouse?"),
    ("Warehouse W / Refrigerated storage", "The maximum holding time is twelve hours.",
     "How long can chilled freight wait at the west warehouse?"),
    ("Export itinerary / Shipment GL-704", "The carrier departs from gate 18 on Friday.",
     "Where does shipment GL-704 leave from?"),
    ("Export itinerary / Shipment GL-740", "The carrier departs from gate 81 on Friday.",
     "Which gate is used for shipment GL-740?"),
    ("Comité de seguridad / Simulacro", "El ejercicio se realizará el segundo martes de cada mes.",
     "¿Cuándo se celebra la práctica de emergencia?"),
    ("Comité de seguridad / Inspección", "La revisión se realizará el último martes de cada mes.",
     "¿Qué martes está programada la revisión de seguridad?"),
    ("Disaster recovery / West region", "The recovery target is six hours following an outage.",
     "How soon must service be restored after a western outage?"),
    ("Disaster recovery / East region", "The recovery target is two hours following an outage.",
     "What is the restoration deadline for an eastern outage?"),
)


@contextmanager
def vector_endpoint(url):
    previous = os.environ["QDRANT_URL"]
    os.environ["QDRANT_URL"] = url
    try:
        yield
    finally:
        os.environ["QDRANT_URL"] = previous


async def measure(service, user, denied, tokens, expected, rerank):
    ranks = []
    for point, (_, _, question) in zip(expected, CASES, strict=True):
        result = await service.collect(user, tokens["alice"], question, rerank=rerank)
        assert result.mode == "primary" and result.degraded is (not rerank)
        matches = [i for i, hit in enumerate(result.hits, 1) if hit.id == str(point)]
        ranks.append(matches[0] if matches else 0)
    blocked = await service.collect(denied, tokens["bob"], CASES[0][2], rerank=rerank)
    assert not blocked.hits and not blocked.context.sources
    return {"top1": ranks.count(1), "top5": sum(0 < rank <= 5 for rank in ranks),
            "mrr": round(mean(1 / rank if rank else 0 for rank in ranks), 3), "ranks": ranks}


async def main():
    admin_url = os.environ["QDRANT_URL"]
    user = UserContext(user_id="alice", tenant_id="acme", groups=["hr"], clearance=3)
    denied = UserContext(user_id="bob", tenant_id="acme", groups=["engineering"], clearance=2)
    with httpx.Client(base_url="http://api:8000", timeout=10, trust_env=False) as client:
        tokens = {name: token_for(client, name) for name in ("alice", "bob")}
    models = ModelServices()
    retrieval = RetrievalService(models)
    writer, doc_id = VectorWriter(), uuid4()
    point_ids = [uuid4() for _ in CASES]
    bodies = [body for _, body, _ in CASES]
    vectors = models.embeddings.embed_documents(bodies)
    try:
        for variant in ("body", "heading"):
            primary = [(item.bge_dense, item.bge_sparse) for item in vectors]
            if variant == "heading":
                primary = [value for start in range(0, len(CASES), 4)
                           for value in models.embeddings.primary.encode([
                               f"{heading}\n{body}" for heading, body, _ in CASES[start:start + 4]
                           ])]
            points = []
            for i, (heading, body, _) in enumerate(CASES):
                dense, sparse = primary[i]
                points.append({
                    "id": point_ids[i], "payload": {
                        "tenant_id": "acme", "classification": 2, "allowed_users": [],
                        "allowed_groups": ["hr"], "doc_id": str(doc_id),
                        "chunk_id": str(point_ids[i]), "source_name": "embedding-eval.pdf",
                        "source_sha256": "b" * 64, "heading_path": heading, "text": body,
                        "modality": "text", "page": 1, "bbox": [0, 0, 10, 10],
                    }, "vector": {"bge_dense": dense, "bge_sparse": sparse.model_dump(),
                                  "nomic_dense": vectors[i].nomic_dense},
                })
            writer.upsert(points)
            with vector_endpoint("http://qdrant-query:6333"):
                for rerank in (False, True):
                    report = await measure(retrieval, user, denied, tokens, point_ids, rerank)
                    print(json.dumps({"input": variant, "rerank": rerank, **report}), flush=True)
                if variant == "heading":
                    def with_heading(hit):
                        return f"{hit.payload['heading_path']}\n{hit.payload['text']}"

                    with patch("securerag.retrieval.service._text", side_effect=with_heading):
                        report = await measure(retrieval, user, denied, tokens, point_ids, True)
                    print(json.dumps({"input": variant, "rerank": "heading", **report}), flush=True)
    finally:
        with vector_endpoint(admin_url):
            writer.delete_by_doc_id("acme", str(doc_id))


if __name__ == "__main__":
    asyncio.run(main())
