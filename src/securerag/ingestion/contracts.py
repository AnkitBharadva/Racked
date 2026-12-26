from dataclasses import dataclass
from datetime import UTC, datetime
from math import ceil, floor
from pathlib import Path
from uuid import UUID, uuid5

DOCUMENT_NAMESPACE = UUID("75d24f77-5322-4da2-9f2a-0196b22270cb")
UPLOAD_ROOT = Path("/uploads")
JOB_TIMEOUT = 600


def document_id(tenant: str, digest: str) -> UUID:
    return uuid5(DOCUMENT_NAMESPACE, f"{len(tenant)}:{tenant}:{digest}")


def utc_source_day(timestamp: datetime | None) -> int | None:
    return timestamp.astimezone(UTC).date().toordinal() if timestamp else None


def upload_path(job_id: UUID, source_type: str = "pdf") -> Path:
    suffix = {"image": "image", "audio": "audio"}.get(source_type, "pdf")
    return UPLOAD_ROOT / f"{job_id}.{suffix}"


@dataclass(frozen=True)
class PageBox:
    page: int
    bbox: tuple[float, float, float, float]


@dataclass(frozen=True)
class AudioSpan:
    start: float
    end: float
    confidence: float | None

    @property
    def locator(self) -> str:
        start_minutes, start_seconds = divmod(floor(self.start), 60)
        end_minutes, end_seconds = divmod(ceil(self.end), 60)
        return f"{start_minutes:02d}:{start_seconds:02d}-{end_minutes:02d}:{end_seconds:02d}"


@dataclass(frozen=True)
class RowRef:
    table: str
    pk: str

    @property
    def locator(self) -> str:
        return f"{self.table}[id={self.pk}]"


@dataclass(frozen=True)
class ParsedChunk:
    text: str
    modality: str
    heading_path: str | None
    locations: tuple[PageBox, ...]
    ocr_engine: str | None = None
    ocr_agreement: bool | None = None
    bbox_unit: str = "points"
    audio: AudioSpan | None = None
    row_ref: RowRef | None = None


@dataclass(frozen=True)
class ParsedDocument:
    chunks: list[ParsedChunk]
    needs_vlm_pages: list[int]
