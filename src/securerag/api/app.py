import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import Error as PostgresError
from pydantic import BaseModel

from securerag.api.ingest import router as ingest_router
from securerag.api.public import router as public_router
from securerag.api.retrieve import router as retrieve_router
from securerag.auth.routes import router as auth_router
from securerag.embeddings.service import ModelServices

models = ModelServices()
log = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.models = models
    warmup = asyncio.create_task(asyncio.to_thread(models.warmup))
    try:
        yield
    finally:
        await warmup


class ErrorResponse(BaseModel):
    detail: str


app = FastAPI(title="Racked", lifespan=lifespan, responses={
    422: {"model": ErrorResponse, "description": "Invalid request"},
})
app.include_router(auth_router)
app.include_router(ingest_router)
app.include_router(retrieve_router)
app.include_router(public_router)
PROBE_TIMEOUT = 2.0


@app.middleware("http")
async def prevent_response_caching(
    request: Request, call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    try:
        response = await call_next(request)
    except Exception as error:
        log.error("request_failed", error_type=type(error).__name__)
        response = JSONResponse(status_code=500, content={"detail": "Service unavailable"})
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, _error: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": "Invalid request"})


@app.exception_handler(PostgresError)
async def database_unavailable(_: Request, _error: PostgresError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Service unavailable"})


async def tcp_ready(host: str, port: int) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), PROBE_TIMEOUT)
        writer.close()
        return True
    except (OSError, TimeoutError):
        return False


async def qdrant_ready(client: httpx.AsyncClient) -> bool:
    url = os.getenv("QDRANT_URL", "http://qdrant:6333").rstrip("/")
    try:
        return (await client.get(f"{url}/readyz")).status_code == 200
    except (httpx.HTTPError, httpx.InvalidURL):
        return False


@app.get("/healthz")
async def health() -> JSONResponse:
    redis = urlsplit(os.getenv("REDIS_URL", "redis://redis:6379/0"))
    async with httpx.AsyncClient(timeout=PROBE_TIMEOUT, trust_env=False) as client:
        qdrant, falkordb, postgres, queue = await asyncio.gather(
            qdrant_ready(client),
            tcp_ready(
                os.getenv("FALKORDB_HOST", "falkordb"),
                int(os.getenv("FALKORDB_PORT", "6379")),
            ),
            tcp_ready("postgres", 5432),
            tcp_ready(redis.hostname or "redis", redis.port or 6379),
        )

    dependencies = {
        "qdrant": qdrant,
        "falkordb": falkordb,
        "postgres": postgres,
        "redis": queue,
    }
    ready = all(dependencies.values())
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ok" if ready else "unavailable",
            "dependencies": dependencies,
            "models": models.health(),
        },
    )
