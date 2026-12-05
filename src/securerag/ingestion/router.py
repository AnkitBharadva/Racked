from pathlib import Path

from securerag.ingestion.contracts import ParsedDocument


def is_pdf(header: bytes) -> bool:
    return header.startswith(b"%PDF-")


def parse(path: Path, source_type: str) -> ParsedDocument:
    if source_type != "pdf":
        raise NotImplementedError("Only PDF ingestion is supported")
    from securerag.ingestion.parsers.pdf import parse_pdf

    return parse_pdf(path)
