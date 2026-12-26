from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials
from psycopg import Error as PostgresError
from pydantic import BaseModel, ConfigDict, StringConstraints

from securerag.auth.context import UserContext
from securerag.auth.routes import bearer, get_user_context, unauthorized
from securerag.auth.store import connect_policy
from securerag.generation.context_builder import Source
from securerag.retrieval.filters import MetadataFilters
from securerag.retrieval.service import RetrievalService

router = APIRouter(prefix="/debug", tags=["debug"])


class RetrieveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    filters: MetadataFilters | None = None


class DebugHit(BaseModel):
    chunk_id: str
    score: float


class DebugResult(BaseModel):
    mode: str
    degraded: bool
    hits: list[DebugHit]
    sources: dict[str, Source]


@router.post("/retrieve", response_model=DebugResult)
async def debug_retrieve(
    body: RetrieveRequest, request: Request,
    user: Annotated[UserContext, Depends(get_user_context)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
) -> DebugResult:
    if credentials is None:
        raise unauthorized()
    try:
        async with await connect_policy() as db:
            cursor = await db.execute(
                "SELECT role FROM users WHERE tenant_id = %s AND user_id = %s",
                (user.tenant_id, user.user_id),
            )
            if await cursor.fetchone() != ("admin",):
                raise HTTPException(403, "Retrieval debug denied")
        result = await RetrievalService(request.app.state.models).retrieve(
            user, credentials.credentials, body.query, filters=body.filters,
        )
    except (PostgresError, ValueError):
        raise HTTPException(503, "Retrieval unavailable") from None
    return DebugResult(
        mode=result.mode, degraded=result.degraded,
        hits=[DebugHit(chunk_id=str(hit.id), score=hit.score) for hit in result.hits],
        sources=result.context.sources,
    )
