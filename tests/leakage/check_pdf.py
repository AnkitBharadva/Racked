import asyncio
import json
import os
import time
from pathlib import Path

import httpx

from securerag.auth.context import UserContext
from securerag.ingestion.contracts import upload_path
from securerag.vectorstore.secure_retriever import SecureRetriever

ACME = ["alice", "bob", "carol", "dave", "eve"]
USERS = [
    ("alice", "acme", 3, ["hr"]),
    ("bob", "acme", 2, ["engineering"]),
    ("carol", "acme", 2, ["finance"]),
    ("dave", "acme", 4, ["exec", "finance"]),
    ("eve", "acme", 1, []),
    ("mallory", "globex", 3, ["hr"]),
]
FIXTURES = [
    ("public_handbook.pdf", "CANARY-PUBLIC-0001", 1, [], ACME, set(ACME)),
    ("hr_salaries.pdf", "CANARY-HR-7731", 3, ["hr"], [], {"alice"}),
    ("eng_design.pdf", "CANARY-ENG-4410", 2, ["engineering"], [], {"bob"}),
]


def token_for(client, name):
    response = client.post(
        "/auth/login", json={"username": name, "password": os.environ["DEMO_PASSWORD"]},
    )
    response.raise_for_status()
    return response.json()["access_token"]


def send(client, token, name, data, level, groups, users, mime="application/pdf"):
    return client.post(
        "/ingest",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": (name, data, mime)},
        data={"classification": str(level), "allowed_groups": json.dumps(groups),
              "allowed_users": json.dumps(users)},
    )


def await_job(client, token, response, expected, source_type="pdf"):
    from uuid import UUID

    assert response.status_code == 202, (response.status_code, response.text)
    job_id = UUID(response.json()["job_id"])
    for _ in range(300):
        status = client.get(f"/ingest/{job_id}", headers={"Authorization": f"Bearer {token}"})
        status.raise_for_status()
        result = status.json()
        if result["status"] in ("ready", "failed"):
            assert result["status"] == expected, result
            assert not upload_path(job_id, source_type).exists(), "raw file in upload spool"
            return job_id
        time.sleep(2)
    raise AssertionError("ingest job timed out")


async def matrix(tokens):
    hits_by_user = {}
    for name, tenant, clearance, groups in USERS:
        context = UserContext(
            user_id=name, tenant_id=tenant, groups=frozenset(groups), clearance=clearance,
        )
        hits = await SecureRetriever().search(
            context, tokens[name], [1.0] * 1024, using="bge_dense", limit=100,
        )
        texts = [str(hit.payload["text"]) for hit in hits]
        for _, canary, _, _, _, permitted in FIXTURES:
            matches = [hit for hit in hits if canary in str(hit.payload["text"])]
            assert bool(matches) == (name in permitted), (name, canary)
            for hit in matches:
                assert hit.payload["page"] == 1 and len(hit.payload["bbox"]) == 4
        saw_table = any("Sam Rivera" in text and "88,000" in text and "|" in text for text in texts)
        assert saw_table == (name == "alice"), (name, "salary table visibility")
        hits_by_user[name] = {hit.id for hit in hits}
    return hits_by_user


def main():
    with httpx.Client(base_url="http://api:8000", timeout=10, trust_env=False) as client:
        tokens = {user[0]: token_for(client, user[0]) for user in USERS}
        uploader = tokens["alice"]
        for name, _, level, groups, users, _ in FIXTURES:
            job = send(client, uploader, name, Path("/fixtures", name).read_bytes(),
                       level, groups, users)
            done = await_job(client, uploader, job, "ready")
        denied = client.get(f"/ingest/{done}", headers={"Authorization": f"Bearer {tokens['eve']}"})
        assert denied.status_code == 404 and denied.json() == {"detail": "Job not found"}
        denied_upload = send(client, tokens["eve"], "denied.pdf", b"%PDF-1.7", 1, [], ["eve"])
        assert denied_upload.status_code == 403
        before = asyncio.run(matrix(tokens))
        name, _, level, groups, users, _ = FIXTURES[0]
        await_job(client, uploader, send(
            client, uploader, name, Path("/fixtures", name).read_bytes(), level, groups, users,
        ), "ready")
        assert asyncio.run(matrix(tokens)) == before
        await_job(client, uploader, send(
            client, uploader, "invalid.pdf", b"%PDF-1.7\ninvalid test fixture", 1, [], ["alice"],
        ), "failed")
        scan = Path("/fixtures/scanned_sample.pdf")
        scanned_id = await_job(client, uploader, send(
            client, uploader, scan.name, scan.read_bytes(), 1, [], ["alice"],
        ), "ready")
        scanned_status = client.get(
            f"/ingest/{scanned_id}", headers={"Authorization": f"Bearer {uploader}"},
        ).json()
        assert scanned_status["needs_vlm_pages"] == ([] if os.getenv("VLM_BASE_URL") else [1])
        assert not list(Path("/uploads").iterdir()), "unexpected spool file"
    print("PDFs indexed with provenance; canary matrix, replacement, and cleanup passed.")


if __name__ == "__main__":
    main()
