import os
from typing import cast

from psycopg import AsyncConnection

from securerag.auth.context import UserContext


async def connect_policy() -> AsyncConnection[tuple[object, ...]]:
    return await AsyncConnection.connect(
        host="postgres",
        dbname=os.environ["POSTGRES_DB"],
        user="rag_api",
        password=os.environ["RAG_API_PASSWORD"],
        connect_timeout=3,
        options="-c statement_timeout=3000",
    )


async def find_credentials(username: str) -> tuple[str, str, str] | None:
    async with await connect_policy() as connection:
        cursor = await connection.execute(
            "SELECT user_id, tenant_id, password_hash FROM users WHERE username = %s",
            (username,),
        )
        return cast(tuple[str, str, str] | None, await cursor.fetchone())


async def load_user_context(user_id: str, tenant_id: str) -> UserContext | None:
    async with await connect_policy() as connection:
        cursor = await connection.execute(
            """
            SELECT u.clearance,
                   COALESCE(array_agg(m.group_id) FILTER (WHERE m.group_id IS NOT NULL), '{}')
            FROM users u
            LEFT JOIN memberships m USING (tenant_id, user_id)
            WHERE u.user_id = %s AND u.tenant_id = %s
            GROUP BY u.clearance
            """,
            (user_id, tenant_id),
        )
        row = cast(tuple[int, list[str]] | None, await cursor.fetchone())
    if row is None:
        return None
    clearance, groups = row
    return UserContext(
        user_id=user_id, tenant_id=tenant_id, groups=frozenset(groups), clearance=clearance
    )
