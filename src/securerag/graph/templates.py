import json
import os
from functools import lru_cache
from importlib.resources import files
from typing import Literal, TypedDict

Template = Literal[
    "neighbours", "paths", "mentions", "link", "document", "row", "mention",
    "row_mention", "relation", "delete_edges", "delete_nodes",
]


@lru_cache(maxsize=11)
def query_text(template: Template) -> str:
    return files("securerag.graph").joinpath("queries", f"{template}.cypher").read_text(
        encoding="utf-8",
    )


def bind(template: Template, params: dict[str, object]) -> str:
    arguments = " ".join(f"{key}={json.dumps(value, ensure_ascii=False)}"
                         for key, value in params.items())
    return f"CYPHER {arguments} {query_text(template)}"


class RedisOptions(TypedDict):
    host: str
    port: int
    password: str
    socket_timeout: int
    socket_connect_timeout: int
    decode_responses: bool


def redis_options() -> RedisOptions:
    return {
        "host": os.getenv("FALKORDB_HOST", "falkordb"),
        "port": int(os.getenv("FALKORDB_PORT", "6379")),
        "password": os.environ["FALKORDB_PASSWORD"],
        "socket_timeout": 3, "socket_connect_timeout": 2, "decode_responses": True,
    }


def graph_lock(tenant_id: str) -> str:
    return f"graph_sources:{tenant_id}"
