"""Run against the demo Compose stack with `make test-e2e`."""

import asyncio
import json
import os
from pathlib import Path
from uuid import UUID

import httpx

from securerag.api.app import app
from securerag.api.public import get_groq
from securerag.embeddings.service import ModelServices
from securerag.generation.groq_client import GroqClient
from securerag.generation.service import REFUSAL

SALARY = "What is Sam Rivera's annual salary?"
HANDBOOK = "When is the annual company holiday schedule published?"
FIXTURES = {"public_handbook.pdf", "hr_salaries.pdf", "eng_design.pdf"}
EXPECTED = {
    "alice": {"public_handbook.pdf", "hr_salaries.pdf"},
    "bob": {"public_handbook.pdf", "eng_design.pdf"},
    "carol": {"public_handbook.pdf"}, "dave": {"public_handbook.pdf"},
    "eve": {"public_handbook.pdf"}, "mallory": set(),
}


def provider(request):
    body = json.loads(request.content)
    data = json.loads(body["messages"][1]["content"])
    if "claim" in data:
        evidence = " ".join(data["evidence"])
        content = {"entailed": (
            ("Sam Rivera" in evidence and "88,000" in evidence and "88,000" in data["claim"])
            or ("published in January" in evidence and "January" in data["claim"])
        )}
    else:
        claim = ({"text": "Sam Rivera's annual salary is $88,000."}
                 if data["question"] == SALARY else
                 {"text": "The annual company holiday schedule is published in January."})
        term = "Sam Rivera" if data["question"] == SALARY else "published in January"
        claims = []
        for number, passage in enumerate(data["sources"].split("<untrusted-source")[1:], 1):
            if term in passage and (term != "Sam Rivera" or "88,000" in passage):
                claims.append({**claim, "sources": [f"S{number}"]})
                break
        content = {"claims": claims, "answer_unknown": not claims}
    return httpx.Response(200, json={"choices": [{
        "finish_reason": "stop", "message": {"content": json.dumps(content)},
    }]})


def headers(token):
    return {"Authorization": f"Bearer {token}"}


async def verify(tokens):
    async def fake_groq():
        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
            yield GroqClient(client)

    app.state.models = ModelServices()
    app.dependency_overrides[get_groq] = fake_groq
    core = {}
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            for name, token in tokens.items():
                auth = headers(token)
                profile = await client.get("/auth/me", headers=auth)
                assert profile.status_code == 200 and profile.json()["user_id"] == name
                listing = await client.get("/documents", headers=auth)
                listing.raise_for_status()
                names = {item["source_name"] for item in listing.json()}
                assert names & FIXTURES == EXPECTED[name], (name, names)
                body = {"question": SALARY, "filters": {"document_name": "hr_salaries.pdf"}}
                response = await client.post("/query", headers=auth, json=body)
                response.raise_for_status()
                assert response.headers["cache-control"] == "no-store"
                record = response.json()
                UUID(record["request_id"])
                if name == "alice":
                    assert "$88,000" in record["answer"] and "[S" in record["answer"], record
                    citation, = record["citations"]
                    assert citation["source_name"] == "hr_salaries.pdf" and citation["locations"]
                    assert "Sam Rivera" in citation["snippet"]
                else:
                    assert record["answer"] == REFUSAL and not record["citations"]
                    assert "88,000" not in response.text
                core[name] = record
                response = await client.post("/query", headers=auth, json={
                    "question": HANDBOOK, "filters": {"document_name": "public_handbook.pdf"},
                })
                response.raise_for_status()
                assert ("January" in response.json()["answer"]) == (name != "mallory")
                assert (await client.get("/audit", headers=auth)).status_code == (
                    200 if name == "dave" else 403
                )

            bob = headers(tokens["bob"])
            missing = await client.post("/query", headers=bob, json={
                "question": SALARY, "filters": {"document_name": "missing_salaries.pdf"},
            })
            missing.raise_for_status()
            assert {k: v for k, v in missing.json().items() if k != "request_id"} == {
                k: v for k, v in core["bob"].items() if k != "request_id"
            }
            admin = headers(tokens["dave"])
            logs = await client.get("/audit", headers=admin)
            logs.raise_for_status()
            entries = {row["request_id"]: row for row in logs.json()}
            assert entries[core["alice"]["request_id"]]["claim_count"] == 1
            assert entries[core["bob"]["request_id"]]["claim_count"] == 0
            assert core["mallory"]["request_id"] not in entries
            filtered = await client.get("/audit", headers=admin, params={"user_id": "bob"})
            assert filtered.json() and all(row["user_id"] == "bob" for row in filtered.json())

            # Drive the real PostgreSQL counter with concurrent requests from one identity.
            os.environ["QUERY_LIMIT_PER_MINUTE"] = "1"
            try:
                rates = await asyncio.gather(*(client.post(
                    "/query", headers=headers(tokens["eve"]), json={
                        "question": SALARY, "filters": {"document_name": "missing_salaries.pdf"},
                    },
                ) for _ in range(3)))
                assert any(response.status_code == 429 for response in rates)
                assert all(response.status_code in (200, 429) for response in rates)
                assert all(response.headers["retry-after"] == "60" for response in rates
                           if response.status_code == 429)
            finally:
                os.environ.pop("QUERY_LIMIT_PER_MINUTE", None)
    finally:
        app.dependency_overrides.pop(get_groq)


def main():
    from check_pdf import FIXTURES as uploads
    from check_pdf import USERS, await_job, send, token_for

    os.environ["GROQ_API_KEY"] = "mock-transport-only"
    with httpx.Client(base_url="http://api:8000", timeout=10, trust_env=False) as client:
        tokens = {name: token_for(client, name) for name, *_ in USERS}
        assert client.get("/docs").status_code == 200
        assert "/query" in client.get("/openapi.json").json()["paths"]
        for name, _, level, groups, users, _ in uploads:
            data = Path("/fixtures", name).read_bytes()
            await_job(client, tokens["dave"], send(
                client, tokens["dave"], name, data, level, groups, users,
            ), "ready")
    asyncio.run(verify(tokens))
    print("Public API passed for all six identities, including citations, rate limits, and audit.")


if __name__ == "__main__":
    main()
