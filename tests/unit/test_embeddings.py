import numpy as np
import pytest

from securerag.embeddings.breaker import CircuitBreaker, CircuitOpen
from securerag.embeddings.models import BgeM3Embedder, ModelUnavailable, NomicEmbedder
from securerag.embeddings.service import EmbeddingService, RerankService

pytestmark = pytest.mark.unit


def test_bge_output_format_and_duplicate_token_weights(monkeypatch):
    model = BgeM3Embedder()
    monkeypatch.setattr(
        model._model, "run",
        lambda _: (
            [np.ones((1, 1024)), np.array([[[4.0], [0.2], [0.9], [0.4], [8.0]]])],
            {"input_ids": [[0, 17, 17, 9, 1]]},
        ),
    )
    [(dense, sparse)] = model.encode(["text"])
    assert len(dense) == 1024
    assert all(type(value) is float for value in dense)
    assert sum(value**2 for value in dense) == pytest.approx(1)
    assert sparse.indices == [9, 17]
    assert sparse.values == pytest.approx([0.4, 0.9])


def test_nomic_prefixes_and_document_vectors(monkeypatch):
    model = NomicEmbedder()
    seen = []

    def run(texts):
        seen.extend(texts)
        return [np.arange(768).reshape(1, 768)], {}

    monkeypatch.setattr(model._model, "run", run)
    doc = model.encode(["same text"], query=False)
    query = model.encode(["same text"], query=True)
    assert seen == ["search_document: same text", "search_query: same text"]
    assert len(doc[0]) == len(query[0]) == 768
    assert sum(value**2 for value in query[0]) == pytest.approx(1)


def test_breaker_opens_and_recovers_with_a_single_probe():
    now = [0.0]
    breaker = CircuitBreaker(2, 5, clock=lambda: now[0])

    def fail():
        raise ModelUnavailable("synthetic failure")

    for expected in ["closed", "open"]:
        with pytest.raises(ModelUnavailable):
            breaker.call(fail)
        assert breaker.state == expected
    with pytest.raises(CircuitOpen):
        breaker.call(fail)
    now[0] = 5
    assert breaker.state == "half-open"

    def probe():
        with pytest.raises(CircuitOpen):
            breaker.call(lambda: None)
        return 42

    assert breaker.call(probe) == 42
    assert breaker.state == "closed"


def test_embedding_failover_keeps_the_nomic_vector_name(monkeypatch):
    primary, fallback = BgeM3Embedder(), NomicEmbedder()

    def fail(_):
        raise ModelUnavailable("synthetic failure")

    monkeypatch.setattr(primary, "encode", fail)
    monkeypatch.setattr(fallback, "encode", lambda texts, *, query: [[1.0] * 768])
    service = EmbeddingService(primary, fallback, CircuitBreaker(1, 60), CircuitBreaker(1, 60))
    assert service.embed_query("question").dense_name == "nomic_dense"
    assert service.primary_breaker.state == "open"
    with pytest.raises(CircuitOpen):
        service.embed_documents(["a document cannot be indexed with partial vectors"])


def test_reranking_preserves_order_when_model_fails():
    class Scorer:
        def score(self, query, passages):
            if query == "fail":
                raise ModelUnavailable("synthetic failure")
            return [0.0, 1.0]

    service = RerankService(Scorer(), CircuitBreaker(1, 60))
    candidates = ["first", "second"]
    assert service.rerank("ok", candidates, text_of=str).candidates == ["second", "first"]
    failed = service.rerank("fail", candidates, text_of=str)
    assert failed.candidates == candidates and failed.degraded
    assert service.rerank("ok", candidates, text_of=str).degraded
