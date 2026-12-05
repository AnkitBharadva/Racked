import os
import socket

from redis import Redis
from rq import Worker
from rq.serializers import JSONSerializer

from securerag.worker.pdf_jobs import mark_failed


def main() -> None:
    with Redis.from_url(os.environ["REDIS_URL"]) as connection:
        Worker(
            ["default"],
            name=socket.gethostname(),
            connection=connection,
            serializer=JSONSerializer,
            work_horse_killed_handler=mark_failed,
        ).work()


if __name__ == "__main__":
    main()
