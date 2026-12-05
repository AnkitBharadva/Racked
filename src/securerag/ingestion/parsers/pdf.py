import os
from collections.abc import Callable
from pathlib import Path

from securerag.embeddings.assets import model_root
from securerag.ingestion.contracts import PageBox, ParsedChunk, ParsedDocument

MAX_PAGES = 100


def _scan_pages(path: Path) -> tuple[int, list[int]]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(path)
    try:
        if not 0 < len(pdf) <= MAX_PAGES:
            raise ValueError("PDF page limit exceeded")
        scanned = []
        for number in range(len(pdf)):
            page = pdf[number]
            try:
                text_page = page.get_textpage()
                try:
                    text = text_page.get_text_bounded()
                finally:
                    text_page.close()
            finally:
                page.close()
            if sum(char.isalnum() for char in text) < 8:
                scanned.append(number + 1)
        return len(pdf), scanned
    finally:
        pdf.close()


def parse_pdf(path: Path) -> ParsedDocument:
    total_pages, scanned = _scan_pages(path)
    if len(scanned) == total_pages:
        return ParsedDocument([], scanned)

    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import ConversionStatus, InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling_core.transforms.chunker.hierarchical_chunker import (
        ChunkingDocSerializer,
        ChunkingSerializerProvider,
    )
    from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
    from docling_core.transforms.chunker.tokenizer.base import BaseTokenizer
    from docling_core.transforms.serializer.markdown import MarkdownTableSerializer
    from docling_core.types.doc import DoclingDocument, TableItem
    from tokenizers import Tokenizer

    bge = Tokenizer.from_file(str(model_root() / "bge-m3" / "tokenizer.json"))
    nomic = Tokenizer.from_file(str(model_root() / "nomic-embed-text-v1.5" / "tokenizer.json"))

    class PdfTokenizer(BaseTokenizer):  # type: ignore[misc]
        def count_tokens(self, text: str) -> int:
            return max(len(model.encode(text).ids) for model in (bge, nomic))

        def get_max_tokens(self) -> int:
            return 448

        def get_tokenizer(self) -> Callable[[str], int]:
            return self.count_tokens

    class PdfSerializer(ChunkingSerializerProvider):  # type: ignore[misc]
        def get_serializer(self, doc: DoclingDocument) -> ChunkingDocSerializer:
            return ChunkingDocSerializer(doc=doc, table_serializer=MarkdownTableSerializer())

    options = PdfPipelineOptions(
        do_ocr=False,
        do_table_structure=True,
        artifacts_path=os.getenv("DOCLING_ARTIFACTS") or None,
        accelerator_options=AcceleratorOptions(num_threads=2, device=AcceleratorDevice.CPU),
    )
    converter = DocumentConverter(format_options={
        InputFormat.PDF: PdfFormatOption(pipeline_options=options),
    })
    conversion = converter.convert(path, max_num_pages=MAX_PAGES)
    if conversion.status != ConversionStatus.SUCCESS:
        raise ValueError("PDF conversion did not complete")
    document = conversion.document
    chunker = HybridChunker(
        tokenizer=PdfTokenizer(), merge_peers=False, serializer_provider=PdfSerializer(),
    )
    chunks = []
    for chunk in chunker.chunk(dl_doc=document):
        items = [item.get_ref().resolve(document) for item in chunk.meta.doc_items]
        provenance = [prov for item in items for prov in item.prov]
        if not provenance or any(prov.page_no in scanned for prov in provenance):
            continue
        boxes = tuple(dict.fromkeys(
            PageBox(
                prov.page_no,
                tuple(prov.bbox.to_top_left_origin(
                    page_height=document.pages[prov.page_no].size.height,
                ).as_tuple()),
            )
            for prov in provenance
        ))
        text = chunk.text.strip()
        if text:
            chunks.append(ParsedChunk(
                text=text,
                modality="table" if any(isinstance(item, TableItem) for item in items) else "text",
                heading_path=" / ".join(chunk.meta.headings or []) or None,
                locations=boxes,
            ))
    if not chunks and not scanned:
        raise ValueError("PDF has no indexable text")
    return ParsedDocument(chunks, scanned)
