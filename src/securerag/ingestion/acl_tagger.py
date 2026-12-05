from dataclasses import asdict
from uuid import UUID, uuid5

from securerag.ingestion.contracts import ParsedChunk
from securerag.policy.access import AccessMetadata


def attach_acl(
    chunk: ParsedChunk,
    position: int,
    *,
    doc_id: UUID,
    source_name: str,
    source_sha256: str,
    acl: AccessMetadata,
) -> dict[str, object]:
    if not acl.allowed_users and not acl.allowed_groups:
        raise ValueError("Document requires at least one grant")
    if not chunk.locations:
        raise ValueError("PDF chunk requires page provenance")
    location = chunk.locations[0]
    return {
        **acl.model_dump(mode="json"),
        "doc_id": str(doc_id),
        "chunk_id": str(uuid5(doc_id, str(position))),
        "text": chunk.text,
        "modality": chunk.modality,
        "source_name": source_name,
        "source_sha256": source_sha256,
        "heading_path": chunk.heading_path,
        "page": location.page,
        "bbox": list(location.bbox),
        "locations": [asdict(item) for item in chunk.locations],
    }
