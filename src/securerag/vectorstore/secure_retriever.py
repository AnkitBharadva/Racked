import asyncio
import os
from dataclasses import dataclass

import httpx
import structlog
from pydantic import BaseModel, TypeAdapter, ValidationError

from securerag.auth.context import UserContext
from securerag.embeddings.types import QueryVectors, SparseVector
from securerag.policy.access import AccessMetadata, is_visible
from securerag.policy.qdrant import qdrant_scopes, to_qdrant_filter
from securerag.retrieval.filters import MetadataFilters
from securerag.vectorstore.schema import COLLECTION, DENSE_VECTORS, SPARSE_VECTOR, ScopedToken

log = structlog.get_logger()


class Hit(BaseModel):
    id: str | int
    score: float
    payload: dict[str, object]


HITS = TypeAdapter(list[Hit])
TOKENS = TypeAdapter(list[ScopedToken])


@dataclass(frozen=True)
class SearchResult:
    hits: list[Hit]
    degraded: bool = False


class SecureRetriever:
    async def search(
        self,
        user: UserContext,
        auth_token: str,
        vector: list[float] | SparseVector,
        *,
        using: str,
        limit: int,
    ) -> list[Hit]:
        if limit < 1 or using not in {*DENSE_VECTORS, SPARSE_VECTOR}:
            raise ValueError("Invalid vector name or limit")
        query = vector.model_dump() if isinstance(vector, SparseVector) else vector
        result = await self._search(
            user, auth_token, {"query": query, "using": using, "params": {"exact": True}}, limit,
        )
        return result.hits

    async def hybrid(
        self, user: UserContext, auth_token: str, vectors: QueryVectors, *,
        limit: int, filters: MetadataFilters | None = None,
    ) -> SearchResult:
        if limit < 1:
            raise ValueError("Invalid result limit")
        dense: dict[str, object] = {
            "query": vectors.dense, "using": vectors.dense_name, "params": {"exact": True},
        }
        if vectors.mode == "primary" and vectors.sparse and vectors.sparse.indices:
            return await self._search(
                user, auth_token, {
                    "prefetch": [
                        {**dense, "limit": limit},
                        {"query": vectors.sparse.model_dump(), "using": SPARSE_VECTOR,
                         "limit": limit},
                    ],
                    "query": {"fusion": "rrf"},
                }, limit, filters,
            )
        return await self._search(user, auth_token, dense, limit, filters)

    async def _search(
        self, user: UserContext, auth_token: str, query: dict[str, object],
        limit: int, filters: MetadataFilters | None = None,
        *, chunk_ids: frozenset[str] | None = None,
    ) -> SearchResult:
        scopes = qdrant_scopes(user)
        gate = asyncio.Semaphore(8)
        try:
            async with asyncio.timeout(10), httpx.AsyncClient(
                timeout=3, trust_env=False,
            ) as client:
                signer = os.getenv("QDRANT_SIGNER_URL", "http://qdrant-signer:8001")
                response = await client.post(
                    f"{signer}/tokens", headers={"Authorization": f"Bearer {auth_token}"},
                )
                response.raise_for_status()
                tokens = TOKENS.validate_python(response.json())
                if [token.scope for token in tokens] != scopes:
                    return SearchResult([], degraded=True)
                url = os.environ["QDRANT_URL"]

                async def search_scope(scope: dict[str, str], token: str) -> list[Hit]:
                    async with gate:
                        acl_filter = to_qdrant_filter(scope)
                        if filters:
                            acl_filter["must"].extend(filters.conditions())
                        if chunk_ids is not None:
                            acl_filter["must"].append({
                                "key": "chunk_id", "match": {"any": sorted(chunk_ids)},
                            })
                        body = {**query, "limit": limit, "with_payload": True, "filter": acl_filter}
                        prefetch = query.get("prefetch")
                        if isinstance(prefetch, list):
                            body["prefetch"] = [
                                {**branch, "filter": acl_filter} for branch in prefetch
                            ]
                        reply = await client.post(
                            f"{url}/collections/{COLLECTION}/points/query",
                            headers={"Authorization": f"Bearer {token}"},
                            json=body,
                        )
                        reply.raise_for_status()
                        return HITS.validate_python(reply.json()["result"]["points"])

                batches = await asyncio.gather(
                    *(
                        search_scope(token.scope, token.token.get_secret_value())
                        for token in tokens
                    ),
                    return_exceptions=True,
                )
        except (httpx.HTTPError, ValidationError, ValueError, KeyError, TimeoutError):
            log.warning("vector_search_failed", user_id=user.user_id)
            return SearchResult([], degraded=True)
        unique: dict[str | int, Hit] = {}
        for batch in batches:
            if isinstance(batch, BaseException):
                log.warning("vector_search_failed", user_id=user.user_id)
                return SearchResult([], degraded=True)
            for hit in batch:
                if chunk_ids is not None and str(hit.payload.get("chunk_id")) not in chunk_ids:
                    continue
                try:
                    payload = AccessMetadata.model_validate(hit.payload)
                except ValidationError:
                    continue
                if is_visible(payload, user) and (filters is None or filters.matches(hit.payload)):
                    previous = unique.get(hit.id)
                    if previous is None or hit.score > previous.score:
                        unique[hit.id] = hit
        hits = sorted(unique.values(), key=lambda hit: (-hit.score, str(hit.id)))[:limit]
        return SearchResult(hits)

    async def chunks(
        self, user: UserContext, auth_token: str, ids: list[str],
        filters: MetadataFilters | None = None,
    ) -> SearchResult:
        chunk_ids = frozenset(ids[:30])
        if not chunk_ids:
            return SearchResult([])
        return await self._search(
            user, auth_token, {}, len(chunk_ids), filters, chunk_ids=chunk_ids,
        )
