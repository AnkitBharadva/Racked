import os
from collections import defaultdict
from typing import Any

import structlog
from psycopg import Connection

from securerag.graph.extraction import extract
from securerag.graph.templates import graph_lock
from securerag.graph.writer import GraphWriter

log = structlog.get_logger()


def graph_extraction_enabled() -> bool:
    return os.getenv("GRAPH_EXTRACTION", "disabled") == "groq"


def mark_graph(
    conn: Connection[dict[str, Any]], tenant: str, doc_ids: list[str], status: str,
) -> None:
    if not doc_ids:
        return
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (graph_lock(tenant),))
        conn.execute(
            """INSERT INTO graph_sources (tenant_id, doc_id, graph_status)
               SELECT %s, id, %s FROM unnest(%s::text[]) AS id
               ON CONFLICT (tenant_id, doc_id)
               DO UPDATE SET graph_status = EXCLUDED.graph_status""",
            (tenant, status, doc_ids),
        )


def complete_graph(
    conn: Connection[dict[str, Any]], tenant: str, doc_ids: list[str],
    payloads: list[dict[str, object]],
) -> str:
    enabled = graph_extraction_enabled()
    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    for payload in payloads:
        grouped[str(payload["doc_id"])].append(payload)
    writer = GraphWriter(tenant)
    failed = False
    for doc_id in doc_ids:
        try:
            if enabled or os.getenv("FALKORDB_PASSWORD"):
                writer.delete(doc_id)
            if enabled:
                for payload in grouped[doc_id]:
                    writer.add(payload, extract(str(payload["text"])))
            mark_graph(conn, tenant, [doc_id], "ready" if enabled else "disabled")
        except Exception:
            failed = True
            log.warning("graph_write_failed")
            try:
                mark_graph(conn, tenant, [doc_id], "failed")
            except Exception:
                # The pending state keeps interrupted sources invisible.
                log.warning("graph_status_write_failed")
    return "failed" if failed else "ready" if enabled else "disabled"
