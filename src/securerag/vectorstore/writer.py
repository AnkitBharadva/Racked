import os
from typing import TypedDict
from uuid import UUID

import httpx

from securerag.policy.access import AccessMetadata
from securerag.policy.qdrant import classification_blocks
from securerag.vectorstore.schema import COLLECTION


class Point(TypedDict):
    id: UUID
    vector: dict[str, object]
    payload: dict[str, object]


class VectorWriter:
    def _write(self, method: str, suffix: str, body: dict[str, object]) -> None:
        with httpx.Client(
            base_url=os.environ["QDRANT_URL"],
            headers={"api-key": os.environ["QDRANT_API_KEY"]},
            timeout=10,
            trust_env=False,
        ) as client:
            client.request(
                method, f"/collections/{COLLECTION}/points{suffix}",
                params={"wait": "true", "ordering": "strong"}, json=body,
            ).raise_for_status()

    def upsert(self, points: list[Point]) -> None:
        encoded = []
        for point in points:
            acl = AccessMetadata.model_validate(point["payload"])
            payload = {
                **point["payload"],
                **acl.model_dump(mode="json"),
                "classification_blocks": classification_blocks(acl),
            }
            encoded.append({"id": str(point["id"]), "vector": point["vector"], "payload": payload})
        self._write("PUT", "", {"points": encoded})

    def delete_by_doc_id(self, tenant_id: str, doc_id: str) -> None:
        self._write("POST", "/delete", {"filter": {"must": [
            {"key": "tenant_id", "match": {"value": tenant_id}},
            {"key": "doc_id", "match": {"value": doc_id}},
        ]}})

    def delete_db_rows(self, tenant_id: str, doc_ids: list[str]) -> None:
        self._write("POST", "/delete", {"filter": {"must": [
            {"key": "tenant_id", "match": {"value": tenant_id}},
            {"key": "modality", "match": {"value": "db_row"}},
            {"key": "doc_id", "match": {"any": doc_ids}},
        ]}})
