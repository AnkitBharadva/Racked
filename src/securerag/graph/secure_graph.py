import asyncio
import re
from typing import cast

import structlog
from pydantic import TypeAdapter, ValidationError
from redis import Redis

from securerag.auth.context import UserContext
from securerag.auth.store import connect_policy, load_user_context
from securerag.graph.extraction import entity_name
from securerag.graph.templates import Template, bind, graph_lock, redis_options
from securerag.policy.access import to_cypher_params

Path = tuple[list[str], list[str]]
PATHS = TypeAdapter(list[Path])
NAMES = TypeAdapter(list[tuple[str]])
log = structlog.get_logger()


def _paths(rows: list[object]) -> list[Path]:
    try:
        return PATHS.validate_python(rows)
    except ValidationError:
        return []


def _names(rows: list[object]) -> list[str]:
    try:
        return [name for (name,) in NAMES.validate_python(rows)]
    except ValidationError:
        return []


def _cell(cell: list[object]) -> object:
    kind, value = cell
    if kind == 2 and isinstance(value, str):
        return value
    if kind == 6 and isinstance(value, list):
        return [_cell(item) for item in value]
    raise ValueError("Unexpected FalkorDB result type")


class SecureGraph:
    def _read(self, tenant: str, template: Template, params: dict[str, object]) -> list[object]:
        with Redis(**redis_options()) as client:
            response = client.execute_command(
                "GRAPH.RO_QUERY", f"g_{tenant}", bind(template, params), "--compact",
                "timeout", 1800,
            )
        rows = cast(list[list[list[object]]], response[1])
        return [[_cell(cell) for cell in row] for row in rows]

    async def _query(
        self, user: UserContext, template: Template, params: dict[str, object],
    ) -> list[object]:
        try:
            current = await load_user_context(user.user_id, user.tenant_id)
            if current is None:
                return []
            scope = current.model_copy(update={
                "clearance": min(current.clearance, user.clearance),
                "groups": current.groups & user.groups,
            })
            async with await connect_policy() as db:
                await db.execute(
                    "SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))",
                    (graph_lock(scope.tenant_id),),
                )
                cursor = await db.execute(
                    """SELECT doc_id FROM graph_sources
                       WHERE tenant_id = %s AND graph_status = 'ready'""",
                    (scope.tenant_id,),
                )
                ready_docs = [str(row[0]) for row in await cursor.fetchall()]
                if not ready_docs:
                    return []
                return await asyncio.to_thread(self._read, scope.tenant_id, template, {
                    **to_cypher_params(scope), **params, "ready_docs": ready_docs,
                })
        except Exception:
            log.warning("graph_read_unavailable")
            return []

    async def neighbours(self, user: UserContext, entity: str, depth: int = 1) -> list[Path]:
        return await self.expand(user, [entity], depth=depth)

    async def expand(self, user: UserContext, names: list[str], *, depth: int = 2) -> list[Path]:
        if not names or not 1 <= depth <= 2:
            return []
        rows = await self._query(user, "neighbours", {
            "names": [entity_name(name) for name in names[:30]], "depth": depth,
        })
        return _paths(rows)

    async def paths(self, user: UserContext, a: str, b: str, max_len: int = 4) -> list[Path]:
        if not 1 <= max_len <= 4:
            return []
        rows = await self._query(user, "paths", {
            "start": entity_name(a), "end": entity_name(b), "depth": max_len,
        })
        return _paths(rows)

    async def entities_for_chunks(self, user: UserContext, chunk_ids: list[str]) -> list[str]:
        if not chunk_ids:
            return []
        rows = await self._query(user, "mentions", {"chunk_ids": chunk_ids[:30]})
        return _names(rows)

    async def link_query(self, user: UserContext, query: str) -> list[str]:
        words = re.findall(r"[\w.-]+", query.casefold())[:30]
        names = sorted({
            entity_name(" ".join(words[index:index + size]).rstrip("."))
            for size in range(1, 5) for index in range(len(words) - size + 1)
        })
        if not names:
            return []
        rows = await self._query(user, "link", {"names": names})
        return _names(rows)
