import asyncio
import os
from uuid import UUID

from pydantic import BaseModel, Field

from securerag.audit.retrieval import record_retrieval
from securerag.auth.context import UserContext
from securerag.embeddings.types import Mode
from securerag.generation.citations import Citation, build_citations
from securerag.generation.context_builder import BuiltContext
from securerag.generation.groq_client import MAX_CLAIMS, Claim, GenerationUnavailable, GroqClient
from securerag.generation.verifier import verify_claims
from securerag.retrieval.filters import MetadataFilters
from securerag.retrieval.service import RetrievalService

REFUSAL = "I couldn't find that in the documents you have access to."


class Answer(BaseModel):
    answer: str = REFUSAL
    claims: list[Claim] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    claim_count: int = 0
    citation_count: int = 0
    degraded: bool


class AnswerService:
    def __init__(self, retrieval: RetrievalService, groq: GroqClient) -> None:
        self.retrieval = retrieval
        self.groq = groq
        self.minimum = int(os.getenv("MIN_SUPPORTED_CLAIMS", "1"))
        if not 1 <= self.minimum <= MAX_CLAIMS:
            raise ValueError("MIN_SUPPORTED_CLAIMS must be between 1 and 4")

    async def answer(
        self, user: UserContext, token: str, question: str, *,
        filters: MetadataFilters | None = None, mode: Mode = "primary", rerank: bool = True,
        request_id: UUID | None = None,
    ) -> Answer:
        chunk_ids: list[str] = []
        result = Answer(degraded=True)
        try:
            retrieved = await self.retrieval.collect(
                user, token, question, filters=filters, mode=mode, rerank=rerank,
            )
            chunk_ids = retrieved.chunk_ids
            result = await self._compose(question, retrieved.context, retrieved.degraded)
        finally:
            await record_retrieval(
                user, question, chunk_ids, result.degraded, claim_count=result.claim_count,
                request_id=request_id,
            )
        return result

    async def _compose(self, question: str, context: BuiltContext, degraded: bool) -> Answer:
        if not context.evidence:
            return Answer(degraded=degraded)
        try:
            async with asyncio.timeout(40):
                draft = await self.groq.draft(question, context.text)
                claims, unavailable = await verify_claims(
                    draft, context.evidence, self.groq.entails,
                )
        except (GenerationUnavailable, TimeoutError):
            return Answer(degraded=True)
        degraded = degraded or unavailable
        if len(claims) < self.minimum:
            return Answer(degraded=degraded)
        citations = build_citations(claims, context.evidence)
        return Answer(
            answer="\n".join(
                f"{claim.text} " + " ".join(f"[{source}]" for source in claim.sources)
                for claim in claims
            ),
            claims=claims, citations=citations, claim_count=len(claims),
            citation_count=len(citations), degraded=degraded,
        )
