import os
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Literal, cast
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Security
from fastapi.security import HTTPAuthorizationCredentials
from psycopg.rows import dict_row
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from securerag.auth.context import UserContext
from securerag.auth.routes import bearer, get_user_context, unauthorized
from securerag.auth.store import connect_policy
from securerag.generation.groq_client import GroqClient
from securerag.generation.service import Answer, AnswerService
from securerag.retrieval.filters import MetadataFilters
from securerag.retrieval.service import RetrievalService

router = APIRouter()
CurrentUser = Annotated[UserContext, Depends(get_user_context)]
Role = Literal["reader", "uploader", "admin"]


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    ] = Field(examples=["What is Sam Rivera's annual salary?"])
    filters: MetadataFilters | None = Field(default=None, examples=[{
        "document_name": "hr_salaries.pdf",
    }])


class QueryResponse(Answer):
    request_id: UUID


class Profile(BaseModel):
    user_id: str
    tenant_id: str
    role: Role
    clearance: int
    groups: list[str]


class Document(BaseModel):
    doc_id: UUID
    source_name: str
    source_type: str
    classification: int
    created_at: datetime


class AuditEntry(BaseModel):
    request_id: UUID | None
    user_id: str
    query: str
    claim_count: int
    degraded: bool
    created_at: datetime


async def get_groq() -> AsyncIterator[GroqClient]:
    async with httpx.AsyncClient(trust_env=False) as client:
        yield GroqClient(client)


async def current_role(user: UserContext) -> Role:
    async with await connect_policy() as connection:
        cursor = await connection.execute(
            "SELECT role FROM users WHERE tenant_id = %s AND user_id = %s",
            (user.tenant_id, user.user_id),
        )
        row = await cursor.fetchone()
    if row and row[0] in ("reader", "uploader", "admin"):
        return cast(Role, row[0])
    raise unauthorized()


async def reserve_query(user: UserContext) -> None:
    limit = int(os.getenv("QUERY_LIMIT_PER_MINUTE", "20"))
    if not 1 <= limit <= 600:
        raise ValueError("Invalid query rate limit")
    async with await connect_policy() as connection:
        cursor = await connection.execute(
            """INSERT INTO query_windows AS q (tenant_id, user_id, minute, requests)
               VALUES (%s, %s, date_trunc('minute', statement_timestamp()), 1)
               ON CONFLICT (tenant_id, user_id) DO UPDATE SET
                   minute = GREATEST(q.minute, EXCLUDED.minute),
                   requests = CASE WHEN EXCLUDED.minute > q.minute THEN 1 ELSE q.requests + 1 END
               WHERE EXCLUDED.minute > q.minute OR q.requests < %s
               RETURNING 1""",
            (user.tenant_id, user.user_id, limit),
        )
        if await cursor.fetchone() is None:
            raise HTTPException(429, "Query limit reached", headers={"Retry-After": "60"})


@router.post("/query", tags=["search"], responses={
    429: {"description": "Per-user query limit reached"},
    503: {"description": "Query service unavailable"},
})
async def query(
    body: QueryRequest, request: Request, user: CurrentUser,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
    groq: Annotated[GroqClient, Depends(get_groq)],
) -> QueryResponse:
    """Answer from the signed-in user's sources. A refusal has empty claims and citations."""
    if credentials is None:
        raise unauthorized()
    try:
        await reserve_query(user)
        request_id = uuid4()
        service = AnswerService(RetrievalService(request.app.state.models), groq)
        result = await service.answer(
            user, credentials.credentials, body.question,
            filters=body.filters, request_id=request_id,
        )
    except ValueError:
        raise HTTPException(503, "Query unavailable") from None
    return QueryResponse(**result.model_dump(), request_id=request_id)


@router.get("/auth/me", tags=["auth"])
async def profile(user: CurrentUser) -> Profile:
    return Profile(user_id=user.user_id, tenant_id=user.tenant_id, role=await current_role(user),
                   clearance=user.clearance, groups=sorted(user.groups))


@router.get("/documents", tags=["search"])
async def documents(
    user: CurrentUser, limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Document]:
    """List ready documents visible to the caller, ordered newest first."""
    async with await connect_policy() as connection, connection.cursor(row_factory=dict_row) as db:
        await db.execute(
            """SELECT d.doc_id, d.source_name, d.source_type, d.classification, d.created_at
               FROM documents d
               WHERE d.tenant_id = %s AND d.classification <= %s AND d.status = 'ready'
                 AND EXISTS (
                     SELECT FROM document_acl acl WHERE acl.tenant_id = d.tenant_id
                       AND acl.doc_id = d.doc_id
                       AND (acl.user_id = %s OR acl.group_id = ANY(%s::text[]))
                 )
               ORDER BY d.created_at DESC, d.doc_id LIMIT %s OFFSET %s""",
            (user.tenant_id, user.clearance, user.user_id, sorted(user.groups), limit, offset),
        )
        return [Document.model_validate(row) for row in await db.fetchall()]


@router.get("/audit", tags=["administration"])
async def audit(
    user: CurrentUser, user_id: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    since: AwareDatetime | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[AuditEntry]:
    """Read recent query outcomes for the caller's tenant as an administrator."""
    if await current_role(user) != "admin":
        raise HTTPException(403, "Audit access denied")
    async with await connect_policy() as connection, connection.cursor(row_factory=dict_row) as db:
        await db.execute(
            "SELECT * FROM public.read_query_audit(%s, %s, %s, %s, %s)",
            (user.tenant_id, user.user_id, user_id, since, limit),
        )
        return [AuditEntry.model_validate(row) for row in await db.fetchall()]
