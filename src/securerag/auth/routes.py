from typing import Annotated

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, HTTPException, Security
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, SecretStr

from securerag.auth import store
from securerag.auth.context import UserContext
from securerag.auth.tokens import issue_token, verify_token

router = APIRouter(prefix="/auth", tags=["auth"])
bearer = HTTPBearer(auto_error=False)
hasher = PasswordHasher()
DUMMY_HASH = hasher.hash("unused credential")


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=1024)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


def unauthorized() -> HTTPException:
    return HTTPException(401, "Invalid credentials", headers={"WWW-Authenticate": "Bearer"})


async def get_user_context(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
) -> UserContext:
    if credentials is None:
        raise unauthorized()
    try:
        user_id, tenant_id = verify_token(credentials.credentials)
    except jwt.InvalidTokenError:
        raise unauthorized() from None
    context = await store.load_user_context(user_id, tenant_id)
    if context is None:
        raise unauthorized()
    return context


@router.post("/login")
async def login(request: LoginRequest) -> TokenResponse:
    credentials = await store.find_credentials(request.username)
    password_hash = credentials[2] if credentials is not None else DUMMY_HASH
    try:
        await run_in_threadpool(hasher.verify, password_hash, request.password.get_secret_value())
    except (InvalidHashError, VerificationError):
        raise unauthorized() from None
    if credentials is None:
        raise unauthorized()
    user_id, tenant_id, _ = credentials
    return TokenResponse(access_token=issue_token(user_id, tenant_id))
