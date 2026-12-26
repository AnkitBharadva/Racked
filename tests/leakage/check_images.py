import argparse
import asyncio
import os
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path

import httpx
from check_pdf import USERS, await_job, send, token_for

from securerag.auth.context import UserContext
from securerag.ingestion.contracts import document_id
from securerag.vectorstore.secure_retriever import SecureRetriever

INVOICE_TOKENS = Counter(("canary-fin-9054", "inv-4827", "2026-05-14", "$1,284.50"))
TOKEN = re.compile(r"[$€£]?[a-z0-9]+(?:[.,:/-][a-z0-9]+)*%?", re.IGNORECASE)
FIXTURES = (
    ("finance_invoice_scan.png", "image", "image/png"),
    ("finance_invoice_scan.pdf", "pdf", "application/pdf"),
    ("chart.png", "image", "image/png"),
)


async def verify_hits(tokens, fixture_ids, failed_id=None):
    for name, tenant, clearance, groups in USERS:
        context = UserContext(
            user_id=name, tenant_id=tenant, groups=frozenset(groups), clearance=clearance,
        )
        hits = await SecureRetriever().search(
            context, tokens[name], [1.0] * 1024, using="bge_dense", limit=100,
        )
        assert all(hit.payload["doc_id"] != failed_id for hit in hits)
        for filename, doc_id in fixture_ids.items():
            payloads = [hit.payload for hit in hits if hit.payload["doc_id"] == doc_id]
            assert bool(payloads) == (name in {"carol", "dave"}), (name, filename)
            for payload in payloads:
                assert payload["source_name"] == filename
                assert payload["page"] == 1 and payload["bbox_unit"] == "normalized"
                assert payload["machine_read"] is True
                x1, y1, x2, y2 = payload["bbox"]
                assert 0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1
                if payload["modality"] == "ocr":
                    assert payload["ocr_engine"] in {"qwen3vl-2b", "qwen3vl-4b"}
                    assert type(payload["ocr_agreement"]) is bool
            if not payloads:
                continue
            if filename == "chart.png":
                captions = [p["text"] for p in payloads if p["modality"] == "caption"]
                assert any("bar" in caption.lower() for caption in captions), captions
            else:
                ocr = [p for p in payloads if p["modality"] == "ocr"]
                observed = Counter(
                    token.casefold() for p in ocr for token in TOKEN.findall(p["text"])
                    if any(char.isdigit() for char in token)
                )
                assert observed == INVOICE_TOKENS, (filename, observed, INVOICE_TOKENS)
                if name == "carol":
                    disagreements = sum(not p["ocr_agreement"] for p in ocr)
                    print(f"{filename}: 0/4 critical tokens missed, {disagreements} flagged blocks")


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--if-configured", action="store_true")
    args.add_argument("--failure-only", action="store_true")
    options = args.parse_args()
    if options.if_configured and not os.getenv("VLM_BASE_URL"):
        print("Image leakage check skipped (VLM_BASE_URL is empty).")
        return
    fixtures = {
        name: (kind, mime, Path("/fixtures", name).read_bytes()) for name, kind, mime in FIXTURES
    }
    fixture_ids = {
        name: str(document_id("acme", sha256(data).hexdigest()))
        for name, (_, _, data) in fixtures.items()
    }
    with httpx.Client(base_url="http://api:8000", timeout=10, trust_env=False) as client:
        tokens = {user[0]: token_for(client, user[0]) for user in USERS}
        uploader = tokens["dave"]
        failed_id = None
        if options.failure_only:
            _, mime, data = fixtures["finance_invoice_scan.png"]
            data += b"unavailable-vision-test"
            failed_id = str(document_id("acme", sha256(data).hexdigest()))
            response = send(client, uploader, "vlm_unavailable.png", data, 2, ["finance"], [], mime)
            await_job(client, uploader, response, "failed", "image")
        else:
            for name, (kind, mime, data) in fixtures.items():
                response = send(client, uploader, name, data, 2, ["finance"], [], mime)
                await_job(client, uploader, response, "ready", kind)
        assert not list(Path("/uploads").iterdir()), "unexpected spool file"
        asyncio.run(verify_hits(tokens, fixture_ids, failed_id))
    print("Image and scanned PDF access matrix, provenance, and upload cleanup passed.")


if __name__ == "__main__":
    main()
