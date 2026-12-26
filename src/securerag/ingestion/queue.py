import os
from uuid import UUID

from redis import Redis
from rq import Queue
from rq.job import Callback
from rq.serializers import JSONSerializer

from securerag.ingestion.contracts import JOB_TIMEOUT

SYNC_ORDERS = "securerag.worker.db_jobs.sync_orders"


def _enqueue(job_id: UUID, function: str, arguments: tuple[str, ...], failure: str) -> None:
    with Redis.from_url(
        os.environ.get("REDIS_URL", "redis://redis:6379/0"),
        socket_connect_timeout=3,
        socket_timeout=5,
    ) as redis:
        Queue(connection=redis, serializer=JSONSerializer).enqueue(
            function, *arguments,
            job_id=str(job_id), job_timeout=JOB_TIMEOUT,
            on_failure=Callback(failure),
            result_ttl=60, failure_ttl=300,
        )


def enqueue_upload(job_id: UUID, doc_id: UUID, source_type: str) -> None:
    _enqueue(
        job_id, "securerag.worker.pdf_jobs.ingest_document",
        (str(job_id), str(doc_id), source_type), "securerag.worker.pdf_jobs.mark_failed",
    )


def enqueue_db_sync(job_id: UUID) -> None:
    _enqueue(job_id, SYNC_ORDERS, (str(job_id),), "securerag.worker.db_jobs.mark_db_sync_failed")
