import os
from uuid import UUID

from redis import Redis
from rq import Queue
from rq.job import Callback
from rq.serializers import JSONSerializer

from securerag.ingestion.contracts import JOB_TIMEOUT


def enqueue_pdf(job_id: UUID, doc_id: UUID) -> None:
    with Redis.from_url(
        os.environ.get("REDIS_URL", "redis://redis:6379/0"),
        socket_connect_timeout=3,
        socket_timeout=5,
    ) as redis:
        Queue(connection=redis, serializer=JSONSerializer).enqueue(
            "securerag.worker.pdf_jobs.ingest_pdf",
            str(job_id), str(doc_id),
            job_id=str(job_id), job_timeout=JOB_TIMEOUT,
            on_failure=Callback("securerag.worker.pdf_jobs.mark_failed"),
            result_ttl=60, failure_ttl=300,
        )
