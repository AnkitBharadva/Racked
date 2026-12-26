import os
from dataclasses import dataclass

from fastapi.concurrency import run_in_threadpool

from securerag.audit.retrieval import record_retrieval
from securerag.auth.context import UserContext
from securerag.embeddings.assets import model_root, token_counter
from securerag.embeddings.service import ModelServices
from securerag.embeddings.types import Mode
from securerag.generation.context_builder import BuiltContext, build_context
from securerag.retrieval.filters import MetadataFilters
from securerag.retrieval.graph_expansion import expand_graph
from securerag.vectorstore.secure_retriever import Hit, SecureRetriever


@dataclass(frozen=True)
class RetrievalResult:
    hits: list[Hit]
    context: BuiltContext
    mode: Mode
    degraded: bool

    @property
    def chunk_ids(self) -> list[str]:
        return [str(hit.id) for hit in self.hits]


def _text(hit: Hit) -> str:
    return str(hit.payload["text"])


class RetrievalService:
    def __init__(self, models: ModelServices) -> None:
        self.models = models
        self.retriever = SecureRetriever()
        self.limit = int(os.getenv("RETRIEVAL_TOP_K", "40"))
        self.rerank_limit = int(os.getenv("RERANK_TOP_K", "8"))
        self.context_budget = int(os.getenv("CONTEXT_MAX_TOKENS", "3072"))
        if not (1 <= self.rerank_limit <= self.limit <= 100 and self.context_budget >= 1):
            raise ValueError("Invalid retrieval limits")

    async def retrieve(
        self, user: UserContext, token: str, query: str, *,
        filters: MetadataFilters | None = None, mode: Mode = "primary", rerank: bool = True,
    ) -> RetrievalResult:
        result = await self.collect(user, token, query, filters=filters, mode=mode, rerank=rerank)
        await record_retrieval(user, query, result.chunk_ids, result.degraded)
        return result

    async def collect(
        self, user: UserContext, token: str, query: str, *,
        filters: MetadataFilters | None = None, mode: Mode = "primary", rerank: bool = True,
    ) -> RetrievalResult:
        try:
            vectors = await run_in_threadpool(self.models.embeddings.embed_query, query, mode)
        except Exception:
            return RetrievalResult([], BuiltContext("", {}, 0), "fallback", True)

        result = await self.retriever.hybrid(
            user, token, vectors, limit=self.limit, filters=filters,
        )
        hits = [
            hit for hit in result.hits
            if isinstance(hit.payload.get("text"), str) and hit.payload["text"]
        ]
        if not result.degraded and os.getenv("GRAPH_RETRIEVAL", "0") == "1":
            hits = (await expand_graph(
                user, token, query, hits, self.retriever, filters, self.rerank_limit,
            ))[:self.limit]
        ranked = await run_in_threadpool(
            self.models.reranker.rerank, query, hits[:self.rerank_limit],
            text_of=_text, enabled=rerank,
        )
        hits = [*ranked.candidates, *hits[self.rerank_limit:]]
        degraded = result.degraded or ranked.degraded or vectors.mode == "fallback"
        context = BuiltContext("", {}, 0)
        if hits:
            try:
                context = await run_in_threadpool(self._build, hits, vectors.mode)
            except Exception:
                degraded = True
        return RetrievalResult(hits, context, vectors.mode, degraded)

    def _build(self, hits: list[Hit], mode: Mode) -> BuiltContext:
        model = (
            os.getenv("EMBED_PRIMARY", "bge-m3") if mode == "primary"
            else os.getenv("EMBED_FALLBACK", "nomic-embed-text-v1.5")
        )
        count = token_counter(model_root() / model / "tokenizer.json")
        return build_context(
            hits, count, max_tokens=self.context_budget, max_sources=self.rerank_limit,
        )
