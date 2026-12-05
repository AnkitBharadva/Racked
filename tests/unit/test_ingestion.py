from uuid import uuid4

import pytest

from securerag.ingestion.acl_tagger import attach_acl
from securerag.ingestion.contracts import PageBox, ParsedChunk, document_id
from securerag.ingestion.router import is_pdf
from securerag.policy.access import AccessMetadata

pytestmark = pytest.mark.unit


def test_pdf_header():
    assert is_pdf(b"%PDF-")
    assert not is_pdf(b"<html")


def test_document_identity_is_tenant_scoped():
    assert document_id("acme", "digest") == document_id("acme", "digest")
    assert document_id("acme", "digest") != document_id("globex", "digest")


def test_acl_and_provenance_are_required():
    chunk = ParsedChunk("table", "table", "Heading", (PageBox(1, (2, 3, 4, 5)),))
    metadata = {
        "doc_id": uuid4(), "source_name": "file.pdf", "source_sha256": "a" * 64,
    }
    acl = AccessMetadata(tenant_id="acme", classification=3)
    with pytest.raises(ValueError, match="grant"):
        attach_acl(chunk, 0, acl=acl, **metadata)
    permitted = acl.model_copy(update={"allowed_groups": frozenset({"hr"})})
    tagged = attach_acl(chunk, 0, acl=permitted, **metadata)
    assert tagged["allowed_groups"] == ["hr"]
    assert tagged["page"] == 1 and tagged["bbox"] == [2, 3, 4, 5]
    assert tagged["chunk_id"] == attach_acl(chunk, 0, acl=permitted, **metadata)["chunk_id"]
    with pytest.raises(ValueError, match="provenance"):
        attach_acl(ParsedChunk("no location", "text", None, ()), 0, acl=permitted, **metadata)
