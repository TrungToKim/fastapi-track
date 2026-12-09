"""Milestone 1: problem details for every error, and one structured log record per request."""

import json
import logging
from typing import Any

import pytest
from conftest import PROBLEM_BASE, assert_problem
from fastapi import HTTPException
from pydantic import BaseModel, Field


class _Echo(BaseModel):
    title: str = Field(min_length=1)
    count: int


def _add_test_routes(app: Any) -> None:
    """Routes the tests add to your app, to cause each kind of error."""

    async def boom() -> None:
        raise RuntimeError("database password is hunter2-xyz")

    async def teapot() -> None:
        raise HTTPException(status_code=403, detail="Only the owner can do that")

    async def echo(body: _Echo) -> dict[str, Any]:
        return body.model_dump()

    app.add_api_route("/__test/boom", boom, methods=["GET"])
    app.add_api_route("/__test/forbidden", teapot, methods=["GET"])
    app.add_api_route("/__test/echo", echo, methods=["POST"])


@pytest.fixture
async def routes_client(api, client):
    _add_test_routes(api)
    return client


async def test_an_unknown_route_is_a_404_problem(client) -> None:
    body = assert_problem(await client.get("/no/such/route"), 404)
    assert body["title"], body
    assert body["type"] == PROBLEM_BASE + "not-found", body


async def test_a_wrong_method_is_a_405_problem(client) -> None:
    body = assert_problem(await client.delete("/healthz"), 405)
    assert body["type"] == PROBLEM_BASE + "method-not-allowed", body


async def test_an_http_exception_keeps_its_status_and_detail(routes_client) -> None:
    body = assert_problem(await routes_client.get("/__test/forbidden"), 403)
    assert body["detail"] == "Only the owner can do that", body
    assert body["type"] == PROBLEM_BASE + "forbidden", body


async def test_a_validation_error_is_a_400_problem_with_errors(routes_client) -> None:
    r = await routes_client.post("/__test/echo", json={"title": "", "count": "many"})
    body = assert_problem(r, 400)
    assert body["type"] == PROBLEM_BASE + "validation", body
    errors = body.get("errors")
    assert isinstance(errors, list) and len(errors) == 2, (
        f"a validation problem lists each error in `errors` (here: title and count): {body}"
    )
    text = json.dumps(errors)
    assert "title" in text and "count" in text, f"each error names its field: {errors}"
    assert "many" not in text, "don't echo the input values: one may be a password"
    ok = await routes_client.post("/__test/echo", json={"title": "Gig", "count": 2})
    assert ok.status_code == 200, ok.text


async def test_an_unexpected_error_is_a_500_problem_without_details(routes_client) -> None:
    r = await routes_client.get("/__test/boom")
    body = assert_problem(r, 500)
    assert body["type"] == PROBLEM_BASE + "server-error", body
    assert "hunter2" not in r.text and "RuntimeError" not in r.text, (
        f"a 500 must not show the exception or its message: {r.text}"
    )


def _request_records(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    out = []
    for record in caplog.records:
        try:
            data = json.loads(record.getMessage())
        except ValueError:
            continue
        if isinstance(data, dict) and "path" in data and "status" in data:
            out.append(data)
    return out


def _everything_logged(caplog: pytest.LogCaptureFixture) -> str:
    parts = []
    for record in caplog.records:
        if record.name.split(".")[0] in {"httpx", "httpcore"}:
            continue  # the test client's own log of the URL it requested
        parts.append(record.getMessage())
        parts.append(repr(record.__dict__))
    return "\n".join(parts)


async def test_each_request_is_logged_once_as_json(routes_client, caplog) -> None:
    caplog.set_level(logging.INFO)
    await routes_client.get("/healthz")
    await routes_client.get("/no/such/route")
    await routes_client.get("/__test/boom")
    records = _request_records(caplog)
    assert [(r["path"], r["status"]) for r in records] == [
        ("/healthz", 200),
        ("/no/such/route", 404),
        ("/__test/boom", 500),
    ], (
        "log each request once, through Python's logging (records reach the root logger), as a "
        f"JSON object with method, path, status and durationMs. Got: {records}"
    )
    for record in records:
        assert record.get("method") == "GET", record
        assert isinstance(record.get("durationMs"), int | float), record
        assert record["durationMs"] >= 0, record


async def test_the_request_log_has_no_secrets(routes_client, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    await routes_client.get(
        "/healthz?code=code-SECRET-1&state=state-SECRET-2",
        headers={"Authorization": "Bearer token-SECRET-3", "Cookie": "refresh_token=SECRET-4"},
    )
    await routes_client.post(
        "/__test/echo", json={"title": "pw-SECRET-5", "count": 1}, headers={"X-Api-Key": "SECRET-6"}
    )
    records = _request_records(caplog)
    assert [r["path"] for r in records] == ["/healthz", "/__test/echo"], (
        f"log the path without the query string: {records}"
    )
    logged = _everything_logged(caplog)
    for secret in ["SECRET-1", "SECRET-2", "SECRET-3", "SECRET-4", "SECRET-5", "SECRET-6"]:
        assert secret not in logged, (
            f"{secret!r} was logged: never log query strings, headers, cookies or bodies"
        )
