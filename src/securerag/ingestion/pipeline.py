from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TypedDict
from uuid import UUID

from securerag.embeddings.service import EmbeddingService
from securerag.ingestion.acl_tagger import attach_acl
from securerag.ingestion.router import parse
from securerag.policy.access import AccessMetadata

MAX_CHUNKS = 160


class IndexPoint(TypedDict):
    id: UUID
    vector: dict[str, object]
    payload: dict[str, object]


class IndexWriter(Protocol):
    def upsert(self, points: list[IndexPoint]) -> None: ...

    def delete_by_doc_id(self, tenant_id: str, doc_id: str) -> None: ...


@dataclass(frozen=True)
class PreparedDocument:
    points: list[IndexPoint]
    needs_vlm_pages: list[int]


def prepare(
    path: Path, doc_id: UUID, source_name: str, source_sha256: str,
    acl: AccessMetadata, embeddings: EmbeddingService, source_type: str = "pdf",
    *, source_date: int | None = None,
) -> PreparedDocument:
    parsed = parse(path, source_type)
    if len(parsed.chunks) > MAX_CHUNKS:
        raise ValueError("Document chunk limit exceeded")
    tagged = [
        attach_acl(
            chunk, position, doc_id=doc_id, source_name=source_name,
            source_sha256=source_sha256, acl=acl, source_date=source_date,
        )
        for position, chunk in enumerate(parsed.chunks)
    ]
    vectors = embeddings.embed_documents([chunk.text for chunk in parsed.chunks])
    points: list[IndexPoint] = [
        {"id": UUID(str(payload["chunk_id"])), "payload": payload, "vector": vector.as_qdrant()}
        for payload, vector in zip(tagged, vectors, strict=True)
    ]
    return PreparedDocument(points, parsed.needs_vlm_pages)


def replace_index(
    writer: IndexWriter, tenant: str, doc_id: UUID, document: PreparedDocument,
) -> None:
    writer.delete_by_doc_id(tenant, str(doc_id))
    if document.points:
        writer.upsert(document.points)
