import asyncio
import importlib
from unittest.mock import AsyncMock

import httpx
import pytest

api = importlib.import_module("securerag.api.app")


@pytest.mark.unit
@pytest.mark.parametrize(("qdrant_ready", "code"), [(True, 200), (False, 503)])
def test_health_reports_dependency_status(monkeypatch, qdrant_ready, code):
    monkeypatch.setattr(api, "qdrant_ready", AsyncMock(return_value=qdrant_ready))
    monkeypatch.setattr(api, "tcp_ready", AsyncMock(return_value=True))

    async def request_health():
        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get("/healthz")

    response = asyncio.run(request_health())

    assert response.status_code == code
    assert response.json() == {
        "status": "ok" if qdrant_ready else "unavailable",
        "dependencies": {
            "qdrant": qdrant_ready,
            "falkordb": True,
            "postgres": True,
            "redis": True,
        },
        "models": {
            name: {"warmup": "pending", "circuit": "closed"}
            for name in ("bge", "nomic", "reranker")
        },
    }
