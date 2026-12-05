from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import jwt
import pytest
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError

from securerag.auth import store
from securerag.auth.context import UserContext
from securerag.auth.routes import get_user_context
from securerag.auth.tokens import AUDIENCE, ISSUER, issue_token, verify_token

TEST_KEY = "unit-test-key-for-jwt-validation-only"

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def configure_jwt(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", TEST_KEY)
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("JWT_TTL_MINUTES", "60")


def credentials(token):
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def signed_token(*, expired=False, key=TEST_KEY):
    return jwt.encode(
        {
            "sub": "eve",
            "tenant_id": "acme",
            "iss": ISSUER,
            "aud": AUDIENCE,
            "exp": datetime.now(UTC) + timedelta(minutes=-1 if expired else 5),
            "groups": ["exec"],
            "clearance": 99,
        },
        key,
        algorithm="HS256",
    )


def test_issued_token_round_trip():
    assert verify_token(issue_token("eve", "acme")) == ("eve", "acme")


def test_user_context_is_frozen():
    context = UserContext(user_id="eve", tenant_id="acme", groups=[], clearance=1)
    assert context.groups == frozenset()
    with pytest.raises(ValidationError):
        context.clearance = 99


@pytest.mark.asyncio
async def test_privileges_come_from_database(monkeypatch):
    context = UserContext(user_id="eve", tenant_id="acme", groups=[], clearance=1)
    lookup = AsyncMock(return_value=context)
    monkeypatch.setattr(store, "load_user_context", lookup)
    assert await get_user_context(credentials(signed_token())) is context
    lookup.assert_awaited_once_with("eve", "acme")


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["missing", "expired", "forged", "tampered"])
async def test_invalid_tokens_have_uniform_response(monkeypatch, case):
    from fastapi import HTTPException

    lookup = AsyncMock()
    monkeypatch.setattr(store, "load_user_context", lookup)
    token = {
        "expired": signed_token(expired=True),
        "forged": signed_token(key="different-key-for-jwt-validation-only"),
        "tampered": signed_token().rsplit(".", 1)[0] + ".AAAA",
    }.get(case)
    with pytest.raises(HTTPException) as denied:
        await get_user_context(credentials(token) if token is not None else None)
    assert (denied.value.status_code, denied.value.detail, denied.value.headers) == (
        401,
        "Invalid credentials",
        {"WWW-Authenticate": "Bearer"},
    )
    lookup.assert_not_awaited()
