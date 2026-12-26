from typing import Any
from uuid import UUID

from psycopg import Connection
from rq.job import Job

from securerag.embeddings.service import ModelServices
from securerag.ingestion.acl_tagger import attach_acl
from securerag.ingestion.parsers.dbrows import (
    ORDERS,
    SELECT_MAPPED_ORDERS,
    IndexedRow,
    masked_order_columns,
    parse_order,
    row_document_id,
)
from securerag.vectorstore.writer import Point, VectorWriter
from securerag.worker.graph_jobs import complete_graph, graph_extraction_enabled, mark_graph
from securerag.worker.store import connect_ingest


def _fail(conn: Connection[dict[str, Any]], job_id: UUID) -> None:
    conn.execute(
        """UPDATE public.db_sync_jobs SET status = 'failed', reason = 'processing_failed'
           WHERE job_id = %s AND status IN ('queued', 'processing')""",
        (job_id,),
    )


def mark_db_sync_failed(job: Job, *_: object) -> None:
    with connect_ingest() as conn:
        _fail(conn, UUID(job.args[0]))


def sync_orders(job_id: str) -> None:
    job = UUID(job_id)
    with connect_ingest() as conn:
        lookup = conn.execute(
            "SELECT tenant_id FROM public.db_sync_jobs WHERE job_id = %s AND status = 'queued'",
            (job,),
        ).fetchone()
        if lookup is None:
            return
        tenant = lookup["tenant_id"]
        conn.execute(
            "SELECT pg_advisory_lock(hashtextextended(%s, 0))",
            (f"db_sync:{tenant}:{ORDERS}",),
        )
        claimed = conn.execute(
            """UPDATE public.db_sync_jobs j SET status = 'processing'
               WHERE j.job_id = %s AND j.status = 'queued'
                 AND EXISTS (
                     SELECT FROM public.users u
                     WHERE u.tenant_id = j.tenant_id AND u.user_id = j.owner_id
                       AND u.role = 'admin'
                 )
               RETURNING j.job_id""",
            (job,),
        ).fetchone()
        if claimed is None:
            _fail(conn, job)
            return
        updated, deleted, graph_status = replace_orders(conn, tenant)
        conn.execute(
            """UPDATE public.db_sync_jobs SET status = 'ready', updated_rows = %s,
                   deleted_rows = %s, graph_status = %s WHERE job_id = %s""",
            (updated, deleted, graph_status, job),
        )


def _row_payload(row: IndexedRow) -> dict[str, object]:
    return attach_acl(
        row.chunk, 0, doc_id=row.doc_id, source_name=ORDERS,
        source_sha256=row.fingerprint, acl=row.acl, source_date=row.source_date,
    )


def replace_orders(conn: Connection[dict[str, Any]], tenant: str) -> tuple[int, int, str]:
    masked = masked_order_columns()
    desired = [parse_order(raw, tenant, masked)
               for raw in conn.execute(SELECT_MAPPED_ORDERS, (tenant,))]
    indexed = {
        row["row_pk"]: row["fingerprint"] for row in conn.execute(
            "SELECT row_pk, fingerprint FROM public.orders_index_state WHERE tenant_id = %s",
            (tenant,),
        )
    }
    changed = [row for row in desired if indexed.get(row.pk) != row.fingerprint]
    removed = sorted(indexed.keys() - {row.pk for row in desired})
    if changed:
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO public.orders_index_state (tenant_id, row_pk, fingerprint)
                   VALUES (%s, %s, NULL) ON CONFLICT (tenant_id, row_pk)
                   DO UPDATE SET fingerprint = NULL""",
                [(tenant, row.pk) for row in changed],
            )

    stale = [str(row_document_id(tenant, pk)) for pk in removed]
    stale.extend(str(row.doc_id) for row in changed)
    backfill = []
    if graph_extraction_enabled():
        ready = {row["doc_id"] for row in conn.execute(
            "SELECT doc_id FROM graph_sources WHERE tenant_id = %s AND graph_status = 'ready'",
            (tenant,),
        )}
        existing = ready | set(stale)
        backfill = [row for row in desired if str(row.doc_id) not in existing]
    graph_docs = [*stale, *(str(row.doc_id) for row in backfill)]
    mark_graph(conn, tenant, graph_docs, "pending")
    writer = VectorWriter()
    for start in range(0, len(stale), 128):
        writer.delete_db_rows(tenant, stale[start:start + 128])
    if removed:
        conn.execute(
            """DELETE FROM public.orders_index_state
               WHERE tenant_id = %s AND row_pk = ANY(%s)""",
            (tenant, removed),
        )
    payloads = [_row_payload(row) for row in backfill]
    if not changed:
        return 0, len(removed), complete_graph(conn, tenant, graph_docs, payloads)

    embeddings = ModelServices().embeddings
    for start in range(0, len(changed), 16):
        batch = changed[start:start + 16]
        vectors = embeddings.embed_documents([row.chunk.text for row in batch])
        points: list[Point] = []
        for row, vector in zip(batch, vectors, strict=True):
            payload = _row_payload(row)
            points.append({
                "id": UUID(str(payload["chunk_id"])), "payload": payload,
                "vector": vector.as_qdrant(),
            })
        writer.upsert(points)
        payloads.extend(point["payload"] for point in points)
        with conn.cursor() as cursor:
            cursor.executemany(
                """UPDATE public.orders_index_state SET fingerprint = %s
                   WHERE tenant_id = %s AND row_pk = %s""",
                [(row.fingerprint, tenant, row.pk) for row in batch],
            )
    return len(changed), len(removed), complete_graph(conn, tenant, graph_docs, payloads)
