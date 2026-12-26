import os
from pathlib import Path

from securerag.ingestion.contracts import ParsedDocument


def is_pdf(header: bytes) -> bool:
    return header.startswith(b"%PDF-")


def detect_source(filename: str, header: bytes) -> str | None:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf" and is_pdf(header):
        return "pdf"
    if suffix == ".png" and header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image"
    if suffix in {".jpg", ".jpeg"} and header.startswith(b"\xff\xd8\xff"):
        return "image"
    if suffix == ".mp3" and (
        header.startswith(b"ID3")
        or (len(header) >= 2 and header[0] == 0xff and header[1] & 0xe0 == 0xe0)
    ):
        return "audio"
    if suffix == ".wav" and header[:4] == b"RIFF" and header[8:12] == b"WAVE":
        return "audio"
    if suffix == ".flac" and header.startswith(b"fLaC"):
        return "audio"
    if suffix in {".ogg", ".opus"} and header.startswith(b"OggS"):
        return "audio"
    return None


def parse(path: Path, source_type: str) -> ParsedDocument:
    if source_type == "audio":
        from securerag.ingestion.parsers.audio import parse_audio

        return parse_audio(path)
    if source_type == "image":
        from securerag.ingestion.parsers.image import parse_image

        return parse_image(path)
    if source_type != "pdf":
        raise NotImplementedError("Unsupported source type")
    from securerag.ingestion.parsers.pdf import parse_pdf

    parsed = parse_pdf(path)
    if not parsed.needs_vlm_pages or not os.getenv("VLM_BASE_URL"):
        return parsed
    from securerag.ingestion.parsers.image import parse_scanned_pages

    scanned = parse_scanned_pages(path, parsed.needs_vlm_pages)
    chunks = sorted([*parsed.chunks, *scanned], key=lambda chunk: chunk.locations[0].page)
    return ParsedDocument(chunks, [])
