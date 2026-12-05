import os
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from math import isfinite
from typing import Generic, Protocol, TypeVar

import structlog

from securerag.embeddings.breaker import CircuitBreaker
from securerag.embeddings.models import BgeM3Embedder, NomicEmbedder, Reranker
from securerag.embeddings.types import Mode, QueryVectors, SparseVector, VectorSet

T = TypeVar("T")
log = structlog.get_logger()


class PrimaryEmbedder(Protocol):
    def encode(self, texts: list[str]) -> list[tuple[list[float], SparseVector]]: ...


class FallbackEmbedder(Protocol):
    def encode(self, texts: list[str], *, query: bool) -> list[list[float]]: ...


class Scorer(Protocol):
    def score(self, query: str, passages: list[str]) -> list[float]: ...


@dataclass(frozen=True)
class RerankResult(Generic[T]):
    candidates: list[T]
    degraded: bool


class EmbeddingService:
    def __init__(
        self, primary: PrimaryEmbedder, fallback: FallbackEmbedder,
        primary_breaker: CircuitBreaker, fallback_breaker: CircuitBreaker,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.primary_breaker = primary_breaker
        self.fallback_breaker = fallback_breaker

    def embed_documents(self, texts: list[str]) -> list[VectorSet]:
        results: list[VectorSet] = []
        for start in range(0, len(texts), 16):
            batch = texts[start:start + 16]
            primary = self.primary_breaker.call(partial(self.primary.encode, batch))
            fallback = self.fallback_breaker.call(
                partial(self.fallback.encode, batch, query=False),
            )
            results.extend(
                VectorSet(dense, sparse, nomic)
                for (dense, sparse), nomic in zip(primary, fallback, strict=True)
            )
        return results

    def embed_query(self, text: str, mode: Mode = "primary") -> QueryVectors:
        if mode == "primary":
            try:
                dense, sparse = self.primary_breaker.call(lambda: self.primary.encode([text])[0])
                return QueryVectors("primary", dense, sparse)
            except Exception:
                log.warning("primary_embedding_unavailable")
        dense = self.fallback_breaker.call(lambda: self.fallback.encode([text], query=True)[0])
        return QueryVectors("fallback", dense)


class RerankService:
    def __init__(self, scorer: Scorer, breaker: CircuitBreaker) -> None:
        self.scorer = scorer
        self.breaker = breaker

    def rerank(
        self, query: str, candidates: list[T], *, text_of: Callable[[T], str], enabled: bool = True,
    ) -> RerankResult[T]:
        if not enabled or not candidates:
            return RerankResult(list(candidates), not enabled)
        passages = [text_of(candidate) for candidate in candidates]

        def score() -> list[float]:
            values = self.scorer.score(query, passages)
            if len(values) != len(candidates) or not all(isfinite(value) for value in values):
                raise ValueError("Invalid reranker scores")
            return values

        try:
            scores = self.breaker.call(score)
        except Exception:
            log.warning("reranker_unavailable")
            return RerankResult(list(candidates), True)
        order = sorted(range(len(candidates)), key=scores.__getitem__, reverse=True)
        return RerankResult([candidates[index] for index in order], False)


def _breaker() -> CircuitBreaker:
    return CircuitBreaker(
        int(os.getenv("MODEL_BREAKER_FAILURES", "2")),
        float(os.getenv("MODEL_BREAKER_COOLDOWN_SECONDS", "30")),
    )


class ModelServices:
    def __init__(self) -> None:
        self.embeddings = EmbeddingService(
            BgeM3Embedder(os.getenv("EMBED_PRIMARY") or "bge-m3"),
            NomicEmbedder(os.getenv("EMBED_FALLBACK") or "nomic-embed-text-v1.5"),
            _breaker(), _breaker(),
        )
        self.reranker = RerankService(
            Reranker(os.getenv("RERANKER_MODEL") or "bge-reranker-v2-m3"), _breaker(),
        )
        self.status = {"bge": "pending", "nomic": "pending", "reranker": "pending"}

    def warmup(self, *, include_reranker: bool = True) -> None:
        probe = ["warmup"]
        operations: list[tuple[str, CircuitBreaker, Callable[[], object]]] = [
            ("bge", self.embeddings.primary_breaker, lambda: self.embeddings.primary.encode(probe)),
            (
                "nomic", self.embeddings.fallback_breaker,
                lambda: self.embeddings.fallback.encode(probe, query=True),
            ),
        ]
        if include_reranker:
            operations.append(
                (
                    "reranker", self.reranker.breaker,
                    lambda: self.reranker.scorer.score("warmup", probe),
                ),
            )
        for name, breaker, operation in operations:
            try:
                breaker.call(operation)
            except Exception as error:
                self.status[name] = "unavailable"
                log.warning("model_warmup_failed", model=name, error_type=type(error).__name__)
            else:
                self.status[name] = "ready"

    def health(self) -> dict[str, dict[str, str]]:
        breakers = {
            "bge": self.embeddings.primary_breaker,
            "nomic": self.embeddings.fallback_breaker,
            "reranker": self.reranker.breaker,
        }
        return {
            name: {"warmup": self.status[name], "circuit": breaker.state}
            for name, breaker in breakers.items()
        }


if __name__ == "__main__":
    ModelServices().warmup(include_reranker=False)
