import json
from unittest.mock import AsyncMock

import httpx
import pytest

from securerag.auth.context import UserContext
from securerag.generation.context_builder import build_context
from securerag.generation.groq_client import Draft, GenerationUnavailable, GroqClient
from securerag.generation.service import REFUSAL, AnswerService
from securerag.generation.verifier import verify_claims
from securerag.retrieval.service import RetrievalResult
from securerag.vectorstore.secure_retriever import Hit

pytestmark = pytest.mark.unit


def source(text, **extra):
    return Hit(id="chunk", score=1.0, payload={
        "doc_id": "doc", "chunk_id": "chunk", "source_name": "finance.pdf",
        "source_sha256": "a" * 64, "modality": "text", "text": text, "page": 1,
        "bbox": [0, 0, 32, 32], **extra,
    })


def make_draft(*items):
    return Draft.model_validate({
        "answer_unknown": False,
        "claims": [{"text": text, "sources": ids} for text, ids in items],
    })


@pytest.mark.asyncio
async def test_verifier_drops_unknown_unsupported_and_hallucinated_claims():
    text = "Juniper allocation is exactly 17 units."
    context = build_context([source(text)], len, max_tokens=2000, max_sources=4)
    judge = AsyncMock(return_value=False)
    claims, unavailable = await verify_claims(make_draft(
        (text, ["S1", "S99"]), ("Juniper allocation is exactly 71 units.", ["S1"]),
        ("Juniper allocation is not exactly 17 units.", ["S1"]),
        (text + " [S99]", ["S1"]),
    ), context.evidence, judge)
    assert not unavailable and not claims
    judge.assert_awaited_once_with("Juniper allocation is not exactly 17 units.", [text])
    judge = AsyncMock(return_value=True)
    claims, unavailable = await verify_claims(
        make_draft((text, ["S1", "S1"]), (text, ["S1"])), context.evidence, judge,
    )
    assert not unavailable and [claim.model_dump() for claim in claims] == [
        {"text": text, "sources": ["S1"]},
    ]
    judge.assert_awaited_once_with(text, [text])


@pytest.mark.asyncio
@pytest.mark.parametrize("extra", [
    {"ocr_agreement": False}, {"asr_low_confidence": True},
    {"modality": "audio", "audio_start": 2, "audio_end": 5, "asr_confidence": 0.42},
])
async def test_uncertain_passages_require_stricter_overlap(extra):
    text = "Juniper allocation is exactly 17 units."
    draft = make_draft(("Juniper allocation is reported as 17 units.", ["S1"]))
    for flags, expected in (({}, True), (extra, False)):
        context = build_context([source(text, **flags)], len, max_tokens=2000, max_sources=4)
        judge = AsyncMock(return_value=True)
        claims, _ = await verify_claims(draft, context.evidence, judge)
        assert bool(claims) is expected
        assert bool(judge.await_count) is expected


@pytest.mark.asyncio
async def test_groq_retries_bad_json_once_and_uses_strict_response_schema(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "fixture-key")
    monkeypatch.setenv("GROQ_MODEL_ANSWER", "openai/gpt-oss-120b")
    content = iter(["{", '{"claims":[],"answer_unknown":true}', '{"answer_unknown":"yes"}', "{"])
    sent = []

    def mock(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop", "message": {"content": next(content)},
        }]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as http:
        client = GroqClient(http)
        assert (await client.draft("unknown", "context")).answer_unknown
        with pytest.raises(GenerationUnavailable):
            await client.draft("unknown", "context")
    assert len(sent) == 4
    assert all(body["temperature"] == 0 and "tools" not in body for body in sent)
    assert sent[0]["model"] == "openai/gpt-oss-120b"
    assert sent[0]["response_format"]["json_schema"]["strict"] is True


@pytest.mark.asyncio
async def test_refusal_is_audited_without_exposing_provider_error(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    user = UserContext(user_id="alice", tenant_id="acme", clearance=3, groups=frozenset({"hr"}))
    hit = source("Juniper allocation is exactly 17 units.")
    context = build_context([hit], len, max_tokens=2000, max_sources=4)
    retrieval = AsyncMock()
    retrieval.collect.return_value = RetrievalResult([hit], context, "primary", False)
    audit = AsyncMock()
    monkeypatch.setattr("securerag.generation.service.record_retrieval", audit)

    def unexpected_request(_):
        pytest.fail("An unconfigured provider must not receive the passage")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected_request)) as http:
        result = await AnswerService(retrieval, GroqClient(http)).answer(user, "jwt", "question")
    assert result.answer == REFUSAL and result.degraded
    assert not result.claims and not result.citations
    audit.assert_awaited_once_with(
        user, "question", ["chunk"], True, claim_count=0, request_id=None,
    )


@pytest.mark.asyncio
async def test_minimum_counts_verified_claims_and_suppresses_partial_answer(monkeypatch):
    monkeypatch.setenv("MIN_SUPPORTED_CLAIMS", "2")
    user = UserContext(user_id="alice", tenant_id="acme", clearance=3, groups=frozenset({"hr"}))
    statement = "Juniper allocation is exactly 17 units."
    hit = source(statement)
    context = build_context([hit], len, max_tokens=2000, max_sources=4)
    retrieval = AsyncMock()
    retrieval.collect.return_value = RetrievalResult([hit], context, "primary", False)
    provider = AsyncMock()
    provider.draft.return_value = make_draft((statement, ["S1"]), ("Made-up claim", ["S2"]))
    provider.entails.return_value = True
    audit = AsyncMock()
    monkeypatch.setattr("securerag.generation.service.record_retrieval", audit)

    result = await AnswerService(retrieval, provider).answer(user, "jwt", "question")
    assert result.answer == REFUSAL and result.claim_count == result.citation_count == 0
    provider.entails.assert_awaited_once_with(statement, [statement])
    audit.assert_awaited_once_with(
        user, "question", ["chunk"], False, claim_count=0, request_id=None,
    )
