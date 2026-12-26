import asyncio

from securerag.auth.context import UserContext
from securerag.graph.secure_graph import SecureGraph
from securerag.retrieval.filters import MetadataFilters
from securerag.vectorstore.secure_retriever import Hit, SecureRetriever


async def expand_graph(
    user: UserContext, token: str, query: str, hits: list[Hit],
    retriever: SecureRetriever, filters: MetadataFilters | None, shortlist: int,
) -> list[Hit]:
    graph = SecureGraph()
    linked, mentioned = await asyncio.gather(
        graph.link_query(user, query),
        graph.entities_for_chunks(user, [str(hit.id) for hit in hits[:6]]),
    )
    paths = await graph.expand(user, list(dict.fromkeys([*linked, *mentioned])))
    existing = {str(hit.id) for hit in hits}
    nominated = sorted({cid for _, chunks in paths for cid in chunks} - existing)
    fetched = await retriever.chunks(user, token, nominated, filters)
    extra = [
        hit for hit in fetched.hits if isinstance(hit.payload.get("text"), str)
        and hit.payload["text"] and str(hit.id) not in existing
    ][:2]
    if not extra:
        return hits
    position = max(0, shortlist - len(extra))
    return [*hits[:position], *extra, *hits[position:]]
