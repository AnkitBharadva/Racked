import os
import sys

import httpx

from securerag.vectorstore.schema import COLLECTION, DENSE_VECTORS, SPARSE_VECTOR

INDEXES: dict[str, str | dict[str, str | bool]] = {
    "tenant_id": {"type": "keyword", "is_tenant": True},
    "classification": "integer",
    "classification_blocks": "keyword",
    "allowed_groups": "keyword",
    "allowed_users": "keyword",
    "doc_id": "keyword",
    "chunk_id": "keyword",
    "modality": "keyword",
    "source_name": "keyword",
    "source_date": "integer",
}


def main() -> None:
    with httpx.Client(
        base_url=os.environ["QDRANT_URL"],
        headers={"api-key": os.environ["QDRANT_API_KEY"]},
        timeout=10,
        trust_env=False,
    ) as client:
        path = f"/collections/{COLLECTION}"
        if sys.argv[1:] == ["--verify"]:
            response = client.get(path)
            response.raise_for_status()
            schema = response.json()["result"]["payload_schema"]
            for field, config in INDEXES.items():
                kind = config["type"] if isinstance(config, dict) else config
                if schema.get(field, {}).get("data_type") != kind:
                    raise ValueError(f"Missing expected payload index on {field}")
            print(f"Verified all {len(INDEXES)} payload indexes.")
            return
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
