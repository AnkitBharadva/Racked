from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from psycopg import OperationalError

from securerag.api.app import app
from securerag.auth.context import UserContext
from securerag.auth.routes import get_user_context

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_public_routes_require_authentication_and_omit_validation_input():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as h:
        for path in ("/documents", "/audit", "/auth/me"):
            denied = await h.get(path)
            assert denied.status_code == 401 and denied.json() == {"detail": "Invalid credentials"}
            assert denied.headers["cache-control"] == "no-store"
        denied = await h.post("/query", json={"question": "Question"})
        assert denied.status_code == 401 and denied.json() == {"detail": "Invalid credentials"}
        invalid = await h.post("/auth/login", json={"password": ["private-input"]})
        assert invalid.status_code == 422 and invalid.json() == {"detail": "Invalid request"}
        assert "private-input" not in invalid.text
        spec = (await h.get("/openapi.json")).json()
        assert spec["components"]["schemas"]["QueryRequest"]["properties"]["question"]["examples"]


@pytest.mark.asyncio
async def test_query_rate_limit_and_database_failure_hide_internal_details(monkeypatch):
    async def fake_user():
        return UserContext(user_id="alice", tenant_id="acme", groups=[], clearance=1)

    reserve = AsyncMock(side_effect=[HTTPException(429, "Query limit reached", headers={
        "Retry-After": "60",
    }), OperationalError("private connection details"), RuntimeError("private body details")])
    monkeypatch.setattr("securerag.api.public.reserve_query", reserve)
    monkeypatch.setitem(app.dependency_overrides, get_user_context, fake_user)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as h:
        params = {"json": {"question": "Question"}, "headers": {"Authorization": "Bearer test"}}
        denied = await h.post("/query", **params)
        assert denied.status_code == 429 and denied.headers["retry-after"] == "60"
        unavailable = await h.post("/query", **params)
        assert unavailable.status_code == 503
        assert unavailable.json() == {"detail": "Service unavailable"}
        unexpected = await h.post("/query", **params)
        assert unexpected.status_code == 500
        assert unexpected.json() == unavailable.json()
