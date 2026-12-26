import os
from typing import Any

from psycopg import Connection, connect
from psycopg.rows import dict_row


def connect_ingest() -> Connection[dict[str, Any]]:
    return connect(
        host="postgres", dbname=os.environ["POSTGRES_DB"], user="rag_ingest",
        password=os.environ["RAG_INGEST_PASSWORD"], row_factory=dict_row,
        autocommit=True, connect_timeout=5,
    )
