import os
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import Depends, FastAPI

from securerag.auth.context import UserContext
from securerag.auth.routes import get_user_context
from securerag.policy.qdrant import qdrant_scopes
from securerag.vectorstore.schema import COLLECTION

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)


@app.get("/healthz")
async def health() -> dict[str, bool]:
    return {"ready": True}


@app.post("/tokens")
async def issue_scoped_tokens(
    user: Annotated[UserContext, Depends(get_user_context)],
) -> list[dict[str, object]]:
    key = os.environ["QDRANT_API_KEY"]
    ttl = int(os.getenv("QDRANT_JWT_TTL_SECONDS", "60"))
    if not key or not 1 <= ttl <= 300:
        raise RuntimeError("Invalid Qdrant signing configuration")
    expiry = datetime.now(UTC) + timedelta(seconds=ttl)
    tokens: list[dict[str, object]] = []
    for scope in qdrant_scopes(user):
        claims = {
            "exp": expiry,
            "access": [{"collection": COLLECTION, "access": "r", "payload": scope}],
        }
        tokens.append({"scope": scope, "token": jwt.encode(claims, key, algorithm="HS256")})
    return tokens
