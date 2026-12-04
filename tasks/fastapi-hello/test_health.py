import inspect
from collections.abc import AsyncIterator

import pytest
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_health_answers_ok(client: AsyncClient) -> None:
    r = await client.get("/health")
    assert r.status_code == 200, f"GET /health answered {r.status_code}"
    assert r.headers["content-type"] == "application/json"
    assert r.json() == {"status": "ok"}


async def test_health_is_an_async_def() -> None:
    route = next((r for r in app.routes if isinstance(r, APIRoute) and r.path == "/health"), None)
    assert route is not None, "No /health route found"
    assert inspect.iscoroutinefunction(route.endpoint), "Write the /health function with async def"


async def test_health_allows_only_get(client: AsyncClient) -> None:
    r = await client.post("/health")
    assert r.status_code == 405, f"POST /health answered {r.status_code}"


async def test_root_still_works(client: AsyncClient) -> None:
    r = await client.get("/")
    assert r.status_code == 200
    assert r.json() == {"message": "Welcome to the Orders API"}
