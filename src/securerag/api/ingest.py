import hashlib
import os
from collections.abc import Callable, Coroutine
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.routing import APIRoute
from psycopg import Error as PostgresError
from pydantic import BaseModel, ConfigDict, StringConstraints, TypeAdapter, ValidationError
from redis.exceptions import RedisError

from securerag.auth.context import UserContext
from securerag.auth.routes import get_user_context
from securerag.auth.store import connect_policy
from securerag.ingestion.contracts import document_id, upload_path
from securerag.ingestion.queue import enqueue_db_sync, enqueue_upload
from securerag.ingestion.router import detect_source

Principal = Annotated[str, StringConstraints(min_length=1, max_length=128)]
GRANTS: TypeAdapter[list[str]] = TypeAdapter(Annotated[list[Principal], Form(max_length=128)])
Uploader = Annotated[UserContext, Depends(get_user_context)]


def upload_limit() -> int:
    return int(os.getenv("MAX_UPLOAD_BYTES", "10485760"))


class UploadRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def checked(request: Request) -> Response:
            if request.method == "POST":
                length = request.headers.get("content-length", "")
                if not length.isascii() or not length.isdecimal():
                    raise HTTPException(411, "Content-Length required")
                if len(length) > 12 or int(length) > upload_limit() + 65536:
                    raise HTTPException(413, "Upload exceeds size limit")
            return await handler(request)

        return checked


router = APIRouter(prefix="/ingest", tags=["ingestion"], route_class=UploadRoute)


class StructuredSync(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table: Literal["orders"]
    rule_id: Literal["region_group_map"]


@router.post("/db", status_code=202)
async def sync_database(user: Uploader, _selection: StructuredSync) -> dict[str, UUID]:
    job = uuid4()
    try:
        async with await connect_policy() as connection:
            cursor = await connection.execute(
                "SELECT register_db_sync(%s, %s, %s)",
                (job, user.tenant_id, user.user_id),
            )
            if await cursor.fetchone() != (True,):
                raise HTTPException(403, "Sync denied")
        # Commit before the worker can claim the job.
        await run_in_threadpool(enqueue_db_sync, job)
    except (PostgresError, RedisError, OSError):
        raise HTTPException(503, "Sync unavailable") from None
    return {"job_id": job}


@router.post("", status_code=202)
async def upload(
    user: Uploader,
    file: Annotated[UploadFile, File()],
    classification: Annotated[int, Form(ge=0, le=2147483647)],
    allowed_groups: Annotated[str, Form(max_length=20000)],
    allowed_users: Annotated[str, Form(max_length=20000)],
) -> dict[str, UUID]:
    try:
        groups = sorted(set(GRANTS.validate_json(allowed_groups)))
        users = sorted(set(GRANTS.validate_json(allowed_users)))
    except ValidationError:
        raise HTTPException(422, "Invalid grants") from None
    if not groups and not users:
        raise HTTPException(422, "At least one grant is required")
    filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    source_type = detect_source(filename, await file.read(12))
    if source_type is None:
        raise HTTPException(415, "Only PDF, PNG, JPEG, MP3, WAV, FLAC, and Ogg are supported")
    if len(filename) > 255 or any(ord(char) < 32 for char in filename):
        raise HTTPException(422, "Invalid filename")
    await file.seek(0)

    job_id = uuid4()
    path = upload_path(job_id, source_type)
    queued = False
    try:
        async with await connect_policy() as connection:
            cursor = await connection.execute(
                "SELECT role FROM users WHERE tenant_id = %s AND user_id = %s",
                (user.tenant_id, user.user_id),
            )
            role = await cursor.fetchone()
            if not role or role[0] not in ("uploader", "admin") or classification > user.clearance:
                raise HTTPException(403, "Upload denied")
            digest = hashlib.sha256()
            size = 0
            with path.open("xb") as output:
                while block := await file.read(256 * 1024):
                    size += len(block)
                    if size > upload_limit():
                        raise HTTPException(413, "Upload exceeds size limit")
                    await run_in_threadpool(output.write, block)
                    digest.update(block)
            sha256 = digest.hexdigest()
            doc_id = document_id(user.tenant_id, sha256)
            cursor = await connection.execute(
                "SELECT register_upload(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (job_id, doc_id, user.tenant_id, user.user_id, filename, sha256,
                 source_type, classification, groups, users),
            )
            if await cursor.fetchone() != (True,):
                raise HTTPException(403, "Upload denied")
            await run_in_threadpool(enqueue_upload, job_id, doc_id, source_type)
        queued = True
    except (PostgresError, RedisError, OSError):
        raise HTTPException(503, "Upload unavailable") from None
    finally:
        if not queued:
            path.unlink(missing_ok=True)
    return {"job_id": job_id}


@router.get("/{job_id}")
async def status(job_id: UUID, user: Uploader) -> dict[str, object]:
    async with await connect_policy() as connection:
        cursor = await connection.execute(
            """
            SELECT j.status, j.reason, j.needs_vlm_pages, g.graph_status FROM ingest_jobs j
            LEFT JOIN graph_sources g ON g.tenant_id = j.tenant_id AND g.doc_id = j.doc_id::text
            WHERE j.job_id = %s AND j.tenant_id = %s AND j.owner_id = %s
            """,
            (job_id, user.tenant_id, user.user_id),
        )
        row = await cursor.fetchone()
        if row is not None:
            return {"status": row[0], "reason": row[1], "needs_vlm_pages": row[2],
                    "graph_status": row[3] or "disabled"}
        cursor = await connection.execute(
            """SELECT status, reason, updated_rows, deleted_rows, graph_status FROM db_sync_jobs
               WHERE job_id = %s AND tenant_id = %s AND owner_id = %s""",
            (job_id, user.tenant_id, user.user_id),
        )
        row = await cursor.fetchone()
        if row is None:
            raise HTTPException(404, "Job not found")
        return {
            "status": row[0], "reason": row[1], "updated_rows": row[2], "deleted_rows": row[3],
            "graph_status": row[4],
        }
