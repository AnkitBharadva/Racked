from uuid import UUID

import structlog
from rq.job import Job

from securerag.embeddings.service import ModelServices
from securerag.ingestion.contracts import upload_path, utc_source_day
from securerag.ingestion.pipeline import prepare, replace_index
from securerag.policy.access import AccessMetadata
from securerag.vectorstore.writer import VectorWriter
from securerag.worker.graph_jobs import complete_graph, mark_graph
from securerag.worker.store import connect_ingest as _connect_ingest

log = structlog.get_logger()


def mark_failed(job: Job, *_: object) -> None:
    job_id, doc_id, *kind = job.args
    upload_path(UUID(job_id), kind[0] if kind else "pdf").unlink(missing_ok=True)
    with _connect_ingest() as conn:
        conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (doc_id,))
        row = conn.execute(
            """SELECT j.tenant_id, j.index_started AND NOT EXISTS (
                   SELECT FROM ingest_jobs newer
                   WHERE newer.doc_id = j.doc_id AND newer.sequence > j.sequence
                     AND newer.status = 'ready'
               ) AS rollback_index
               FROM ingest_jobs j
               WHERE j.job_id = %s AND j.status IN ('queued', 'processing')""",
            (UUID(job_id),),
        ).fetchone()
        if row is None:
            return
        if row["rollback_index"]:
            mark_graph(conn, row["tenant_id"], [doc_id], "failed")
            try:
                VectorWriter().delete_by_doc_id(row["tenant_id"], doc_id)
            except Exception:
                log.error("pdf_index_cleanup_failed", job_id=job_id)
        with conn.transaction():
            conn.execute(
                """UPDATE ingest_jobs SET status = 'failed', reason = 'processing_failed'
                   WHERE job_id = %s""",
                (UUID(job_id),),
            )
            conn.execute(
                """UPDATE documents SET status = 'failed'
                   WHERE doc_id = %s AND (status = 'queued' OR %s)""",
                (UUID(doc_id), row["rollback_index"]),
            )


def ingest_pdf(job_id: str, doc_id: str) -> None:
    ingest_document(job_id, doc_id, "pdf")


def ingest_document(job_id: str, doc_id: str, source_type: str) -> None:
    job_uuid, doc_uuid = UUID(job_id), UUID(doc_id)
    path = upload_path(job_uuid, source_type)
    try:
        with _connect_ingest() as conn:
            conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (doc_id,))
            row = conn.execute(
                """
                SELECT j.*, d.source_sha256, d.status AS prior_status, d.created_at
                FROM ingest_jobs j JOIN documents d USING (tenant_id, doc_id)
                WHERE j.job_id = %s AND j.doc_id = %s AND j.status = 'queued'
                  AND d.source_type = %s
                """,
                (job_uuid, doc_uuid, source_type),
            ).fetchone()
            if row is None:
                return
            newer = conn.execute(
                """SELECT 1 FROM ingest_jobs
                   WHERE doc_id = %s AND sequence > %s AND status = 'ready' LIMIT 1""",
                (doc_uuid, row["sequence"]),
            ).fetchone()
            if newer is not None:
                conn.execute(
                    "UPDATE ingest_jobs SET status = 'superseded' WHERE job_id = %s", (job_uuid,),
                )
                return
            conn.execute(
                "UPDATE ingest_jobs SET status = 'processing' WHERE job_id = %s", (job_uuid,),
            )
            writer = VectorWriter()
            stage = "prepare"
            try:
                acl = AccessMetadata.model_validate(row)
                prepared = prepare(
                    path, doc_uuid, row["source_name"], row["source_sha256"],
                    acl, ModelServices().embeddings, source_type,
                    source_date=utc_source_day(row.get("created_at")),
                )
                path.unlink(missing_ok=True)
                mark_graph(conn, acl.tenant_id, [doc_id], "pending")
                conn.execute(
                    "UPDATE ingest_jobs SET index_started = true WHERE job_id = %s", (job_uuid,),
                )
                stage = "index"
                replace_index(writer, acl.tenant_id, doc_uuid, prepared)
                with conn.transaction():
                    conn.execute(
                        """UPDATE documents SET source_name = %s, classification = %s,
                           owner_id = %s, status = 'ready' WHERE doc_id = %s""",
                        (row["source_name"], acl.classification, row["owner_id"], doc_uuid),
                    )
                    conn.execute("DELETE FROM document_acl WHERE doc_id = %s", (doc_uuid,))
                    for kind, principals in (
                        ("group", acl.allowed_groups), ("user", acl.allowed_users),
                    ):
                        for principal in principals:
                            conn.execute(
                                """INSERT INTO document_acl
                                   (tenant_id, doc_id, principal_type, principal_id)
                                   VALUES (%s, %s, %s, %s)""",
                                (acl.tenant_id, doc_uuid, kind, principal),
                            )
                    conn.execute(
                        """UPDATE ingest_jobs SET status = 'ready', needs_vlm_pages = %s,
                           reason = %s
                           WHERE job_id = %s""",
                        (prepared.needs_vlm_pages,
                         "needs_vlm" if prepared.needs_vlm_pages else None, job_uuid),
                    )
            except Exception as error:
                path.unlink(missing_ok=True)
                log.warning("ingest_failed", job_id=job_id, stage=stage,
                            error_type=type(error).__name__)
                if stage == "index":
                    try:
                        writer.delete_by_doc_id(row["tenant_id"], doc_id)
                    except Exception:
                        log.error("pdf_index_cleanup_failed", job_id=job_id)
                with conn.transaction():
                    conn.execute(
                        """UPDATE ingest_jobs SET status = 'failed', reason = 'processing_failed'
                           WHERE job_id = %s""",
                        (job_uuid,),
                    )
                    if stage == "index" or row["prior_status"] != "ready":
                        conn.execute(
                            "UPDATE documents SET status = 'failed' WHERE doc_id = %s", (doc_uuid,),
                        )
                return
            complete_graph(
                conn, acl.tenant_id, [doc_id], [point["payload"] for point in prepared.points],
            )
    finally:
        path.unlink(missing_ok=True)
