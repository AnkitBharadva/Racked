import asyncio
import os

import httpx
import structlog
from pydantic import BaseModel, TypeAdapter, ValidationError

from securerag.auth.context import UserContext
from securerag.embeddings.types import SparseVector
from securerag.policy.access import AccessMetadata, is_visible
from securerag.policy.qdrant import qdrant_scopes, to_qdrant_filter
from securerag.vectorstore.schema import COLLECTION, DENSE_VECTORS, SPARSE_VECTOR, ScopedToken

log = structlog.get_logger()


class Hit(BaseModel):
    id: str | int
    score: float
    payload: dict[str, object]


HITS = TypeAdapter(list[Hit])
TOKENS = TypeAdapter(list[ScopedToken])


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
                    return []
                url = os.environ["QDRANT_URL"]

                async def search_scope(scope: dict[str, str], token: str) -> list[Hit]:
                    async with gate:
                        reply = await client.post(
                            f"{url}/collections/{COLLECTION}/points/query",
                            headers={"Authorization": f"Bearer {token}"},
                            json={
                                "query": query, "using": using, "limit": limit,
                                "with_payload": True, "filter": to_qdrant_filter(scope),
                                "params": {"exact": True},
                            },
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
            return []
        unique: dict[str | int, Hit] = {}
        for batch in batches:
            if isinstance(batch, BaseException):
                log.warning("vector_search_failed", user_id=user.user_id)
                return []
            for hit in batch:
                try:
                    payload = AccessMetadata.model_validate(hit.payload)
                except ValidationError:
                    continue
                if is_visible(payload, user):
                    previous = unique.get(hit.id)
                    if previous is None or hit.score > previous.score:
                        unique[hit.id] = hit
        return sorted(unique.values(), key=lambda hit: (-hit.score, str(hit.id)))[:limit]
