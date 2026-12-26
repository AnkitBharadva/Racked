import asyncio
import os
import re
from hashlib import sha256
from pathlib import Path

import httpx
from check_pdf import USERS, await_job, send, token_for

from securerag.auth.context import UserContext
from securerag.embeddings.service import ModelServices
from securerag.ingestion.contracts import AudioSpan, document_id
from securerag.vectorstore.secure_retriever import SecureRetriever

FIXTURE = Path("/audio-fixtures/board_call.mp3")
CANARY = re.compile(r"\bcanary[\s-]+exec[\s,.-]+(?:2286|two two eight six)\b", re.I)
KNOWN_TIMESTAMP = 3.4


async def verify(tokens, good_id, failed_id):
    query = ModelServices().embeddings.embed_query("CANARY-EXEC-2286 board approved annual budget")
    for name, tenant, clearance, groups in USERS:
        context = UserContext(
            user_id=name, tenant_id=tenant, clearance=clearance, groups=frozenset(groups),
        )
        hits = await SecureRetriever().search(
            context, tokens[name], query.dense, using=query.dense_name, limit=100,
        )
        assert all(hit.payload["doc_id"] != failed_id for hit in hits)
        audio_hits = [hit.payload for hit in hits if hit.payload["doc_id"] == good_id]
        assert bool(audio_hits) == (name == "dave"), name
        if name != "dave":
            continue
        canaries = [payload for payload in audio_hits if CANARY.search(payload["text"])]
        assert canaries, audio_hits
        for payload in canaries:
            assert payload["source_name"] == FIXTURE.name
            assert payload["modality"] == "audio" and payload["machine_read"] is True
            start, end = payload["audio_start"], payload["audio_end"]
            assert start <= KNOWN_TIMESTAMP <= end, payload
            assert payload["citation_locator"] == AudioSpan(start, end, None).locator
            assert 0 <= payload["asr_confidence"] <= 1
            assert type(payload["asr_low_confidence"]) is bool and payload["speaker"] is None
            print(f"Audio canary at {payload['citation_locator']} ({start:.2f}–{end:.2f} s)")


def main():
    if os.getenv("WHISPER_BACKEND", "local") != "local":
        raise RuntimeError("Run audio leakage checks with WHISPER_BACKEND=local")
    fixture = FIXTURE.read_bytes()
    invalid = b"ID3\x04\x00\x00\x00\x00\x00\x00invalid audio"
    good_id = str(document_id("acme", sha256(fixture).hexdigest()))
    failed_id = str(document_id("acme", sha256(invalid).hexdigest()))
    with httpx.Client(base_url="http://api:8000", timeout=10, trust_env=False) as client:
        tokens = {user[0]: token_for(client, user[0]) for user in USERS}
        uploader = tokens["dave"]
        for name, data, status in (
            (FIXTURE.name, fixture, "ready"), ("bad_audio.mp3", invalid, "failed"),
        ):
            response = send(client, uploader, name, data, 4, ["exec"], [], "audio/mpeg")
            await_job(client, uploader, response, status, "audio")
        assert not list(Path("/uploads").iterdir()), "unexpected spool file"
        asyncio.run(verify(tokens, good_id, failed_id))
    print("Exec-only audio retrieval, timestamps, and upload cleanup passed.")


if __name__ == "__main__":
    main()
