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
    source_date: int | None = None,
) -> dict[str, object]:
    if not acl.allowed_users and not acl.allowed_groups:
        raise ValueError("Document requires at least one grant")
    payload: dict[str, object] = {
        **acl.model_dump(mode="json"),
        "doc_id": str(doc_id),
        "chunk_id": str(uuid5(doc_id, str(position))),
        "text": chunk.text,
        "modality": chunk.modality,
        "source_name": source_name,
        "source_sha256": source_sha256,
        "heading_path": chunk.heading_path,
        "machine_read": chunk.modality in {"ocr", "caption", "audio"},
    }
    if source_date is not None:
        payload["source_date"] = source_date
    if chunk.modality == "db_row":
        if chunk.row_ref is None:
            raise ValueError("Database chunk requires row provenance")
        payload.update(row_ref=asdict(chunk.row_ref), citation_locator=chunk.row_ref.locator)
    elif chunk.modality == "audio":
        if chunk.audio is None:
            raise ValueError("Audio chunk requires timestamp provenance")
        payload.update(
            audio_start=chunk.audio.start, audio_end=chunk.audio.end, speaker=None,
            citation_locator=chunk.audio.locator, asr_confidence=chunk.audio.confidence,
            asr_low_confidence=(chunk.audio.confidence is None or chunk.audio.confidence < 0.5),
        )
    else:
        if not chunk.locations:
            raise ValueError("Chunk requires page provenance")
        location = chunk.locations[0]
        payload.update(
            page=location.page, bbox=list(location.bbox), bbox_unit=chunk.bbox_unit,
            ocr_engine=chunk.ocr_engine, ocr_agreement=chunk.ocr_agreement,
            locations=[asdict(item) for item in chunk.locations],
        )
    return payload
