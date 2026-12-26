import os
import socket

from redis import Redis
from rq import Worker
from rq.job import Job
from rq.serializers import JSONSerializer

from securerag.ingestion.queue import SYNC_ORDERS
from securerag.worker.db_jobs import mark_db_sync_failed
from securerag.worker.pdf_jobs import mark_failed


def mark_worker_failure(job: Job, *details: object) -> None:
    if job.func_name == SYNC_ORDERS:
        mark_db_sync_failed(job, *details)
    else:
        mark_failed(job, *details)


def main() -> None:
    with Redis.from_url(os.environ["REDIS_URL"]) as connection:
        Worker(
            ["default"],
            name=socket.gethostname(),
            connection=connection,
            serializer=JSONSerializer,
            work_horse_killed_handler=mark_worker_failure,
        ).work()


if __name__ == "__main__":
    main()
