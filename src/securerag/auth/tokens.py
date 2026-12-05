import os
from datetime import UTC, datetime, timedelta

import jwt

ISSUER = "securerag"
AUDIENCE = "securerag-api"


def signing_key() -> str:
    key = os.environ["JWT_SECRET"]
    if len(key.encode()) < 32 or os.getenv("JWT_ALGORITHM", "HS256") != "HS256":
        raise RuntimeError("Authentication requires HS256 and a JWT secret of at least 32 bytes")
    return key


def issue_token(user_id: str, tenant_id: str) -> str:
    ttl = int(os.getenv("JWT_TTL_MINUTES", "60"))
    if ttl <= 0:
        raise RuntimeError("JWT_TTL_MINUTES must be positive")
    return jwt.encode(
        {
            "sub": user_id,
            "tenant_id": tenant_id,
            "exp": datetime.now(UTC) + timedelta(minutes=ttl),
            "iss": ISSUER,
            "aud": AUDIENCE,
        },
        signing_key(),
        algorithm="HS256",
    )


def verify_token(token: str) -> tuple[str, str]:
    claims = jwt.decode(
        token,
        signing_key(),
        algorithms=["HS256"],
        issuer=ISSUER,
        audience=AUDIENCE,
        options={"require": ["sub", "tenant_id", "exp", "iss", "aud"]},
    )
    user_id, tenant_id = claims["sub"], claims["tenant_id"]
    if not isinstance(user_id, str) or not user_id:
        raise jwt.InvalidTokenError("Invalid subject")
    if not isinstance(tenant_id, str) or not tenant_id:
        raise jwt.InvalidTokenError("Invalid tenant")
    return user_id, tenant_id
