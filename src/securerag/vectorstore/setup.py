import os

import httpx

from securerag.vectorstore.schema import COLLECTION, DENSE_VECTORS, SPARSE_VECTOR

INDEXES: dict[str, str | dict[str, str | bool]] = {
    "tenant_id": {"type": "keyword", "is_tenant": True},
    "classification": "integer",
    "classification_blocks": "keyword",
    "allowed_groups": "keyword",
    "allowed_users": "keyword",
    "doc_id": "keyword",
    "modality": "keyword",
}


def main() -> None:
    with httpx.Client(
        base_url=os.environ["QDRANT_URL"],
        headers={"api-key": os.environ["QDRANT_API_KEY"]},
        timeout=10,
        trust_env=False,
    ) as client:
        path = f"/collections/{COLLECTION}"
        response = client.put(
            path,
            json={
                "vectors": {
                    name: {"size": size, "distance": "Cosine"}
                    for name, size in DENSE_VECTORS.items()
                },
                "sparse_vectors": {SPARSE_VECTOR: {}},
            },
        )
        already_exists = (
            response.status_code in (400, 409)
            and f"`{COLLECTION}` already exists" in response.text
        )
        if not already_exists:
            response.raise_for_status()
        for field, schema in INDEXES.items():
            client.put(
                f"{path}/index", params={"wait": "true"},
                json={"field_name": field, "field_schema": schema},
            ).raise_for_status()


if __name__ == "__main__":
    main()
