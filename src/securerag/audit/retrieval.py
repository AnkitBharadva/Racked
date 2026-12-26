from uuid import UUID

from securerag.auth.context import UserContext
from securerag.auth.store import connect_policy


async def record_retrieval(
    user: UserContext, query: str, chunk_ids: list[str], degraded: bool, *, claim_count: int = 0,
    request_id: UUID | None = None,
) -> None:
    async with await connect_policy() as db:
        await db.execute(
            """INSERT INTO audit_log
               (tenant_id, user_id, query, chunk_ids, claim_count, degraded, request_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (user.tenant_id, user.user_id, query, chunk_ids, claim_count, degraded, request_id),
        )

