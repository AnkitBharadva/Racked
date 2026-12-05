from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid5

DOCUMENT_NAMESPACE = UUID("75d24f77-5322-4da2-9f2a-0196b22270cb")
UPLOAD_ROOT = Path("/uploads")
JOB_TIMEOUT = 600


def document_id(tenant: str, digest: str) -> UUID:
    return uuid5(DOCUMENT_NAMESPACE, f"{len(tenant)}:{tenant}:{digest}")


def upload_path(job_id: UUID) -> Path:
    return UPLOAD_ROOT / f"{job_id}.pdf"


@dataclass(frozen=True)
class PageBox:
    page: int
    bbox: tuple[float, float, float, float]


@dataclass(frozen=True)
class ParsedChunk:
    text: str
    modality: str
    heading_path: str | None
    locations: tuple[PageBox, ...]


@dataclass(frozen=True)
class ParsedDocument:
    chunks: list[ParsedChunk]
    needs_vlm_pages: list[int]
