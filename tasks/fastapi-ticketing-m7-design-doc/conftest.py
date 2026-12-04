"""Test helpers for Ticketly. You don't need to change this file.

The tests need PostgreSQL: run `docker compose up -d --wait` in the repo folder (port 5434), or
point DATABASE_URL (environment or `.env`) at another server. They create a database of their own
(`devtrail_test_<random>`), build it with your migrations (`alembic upgrade head`), empty every
table before each test, and drop the database at the end.
"""

import asyncio
import contextlib
import hashlib
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import asyncpg
import httpx
import jwt
import pytest
import yaml
from alembic import command
from alembic.config import Config
from docker_rules import Dockerfile, parse_dockerfile, read_dockerignore
from fake_github import API, AUTHORIZE_URL, TOKEN_URL, FakeGitHub
from httpx import ASGITransport, AsyncClient, Response
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine

TASK_DIR = Path(__file__).resolve().parent
DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
TIME_LIMIT = 30  # seconds per test; every test of the reference solution takes under 5
START_HINT = (
    "Start it with `docker compose up -d --wait` in the repo folder, "
    "or set DATABASE_URL (environment or .env) to a PostgreSQL you can reach."
)
JWT_SECRET = "test-secret-" + "k" * 40
SITE = "https://ticketly.test"
PROBLEM_JSON = "application/problem+json"
PROBLEM_BASE = "https://ticketly.example/problems/"
# Ticketly's problem types (the shared rule set), plus not-ready (503), method-not-allowed (405)
# and server-error (500).
PROBLEM_SLUGS = frozenset(
    "validation seat-not-in-event idempotency-key-reused seats-taken hold-expired hold-released "
    "hold-used not-on-sale not-a-draft already-cancelled seat-exists email-taken buyers-only "
    "organisers-only not-found unauthenticated invalid-token invalid-credentials "
    "invalid-refresh-token forbidden too-many-requests bad-cursor in-past sign-in-to-link "
    "oauth-not-configured too-large unsupported-image not-ready method-not-allowed "
    "server-error".split()
)

# The task's own checks run from this folder. Your test suite (tests/) runs on its own and is
# graded by test_m6_grading.py; the grader's frozen copy of the app (grader/) is its input.
collect_ignore = ["tests", "grader"]
APP_PORT = "8000"
PASSWORD = "correct horse battery staple"
CLIENT_ID = "ticketly-test"
CLIENT_SECRET = "client-secret-" + "s" * 30
REDIRECT_URI = f"{SITE}/auth/oauth/github/callback"
OAUTH_SETTINGS = {
    "oauth_client_id": CLIENT_ID,
    "oauth_client_secret": CLIENT_SECRET,
    "oauth_redirect_uri": REDIRECT_URI,
    "oauth_authorization_endpoint": AUTHORIZE_URL,
    "oauth_token_endpoint": TOKEN_URL,
    "oauth_api_url": API,
}


class _TestEnv(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = DEFAULT_URL


def server_url() -> URL:
    return make_url(_TestEnv().database_url)


def dsn(url: URL | str) -> str:
    """The same URL for asyncpg itself (no "+asyncpg" in the scheme)."""
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


async def _admin(statement: str) -> None:
    conn = await asyncpg.connect(dsn(server_url()), timeout=5)
    try:
        await conn.execute(statement)
    finally:
        await conn.close()


def alembic_config(db_url: str) -> Config:
    cfg = Config(str(TASK_DIR / "alembic.ini"))
    cfg.attributes["database_url"] = db_url
    cfg.attributes["configure_logger"] = False
    return cfg


def new_database() -> str:
    name = f"devtrail_test_{secrets.token_hex(4)}"
    try:
        asyncio.run(_admin(f'CREATE DATABASE "{name}"'))
    except (OSError, asyncpg.PostgresError, TimeoutError) as e:
        where = server_url().render_as_string(hide_password=True)
        pytest.fail(f"Can't reach PostgreSQL at {where} ({e}). {START_HINT}", pytrace=False)
    return name


def drop_database(name: str) -> None:
    asyncio.run(_admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture(scope="session")
def db_url() -> Iterator[str]:
    """A fresh database for this test run, built by your migrations, dropped at the end."""
    name = new_database()
    url = server_url().set(database=name).render_as_string(hide_password=False)
    try:
        command.upgrade(alembic_config(url), "head")
        yield url
    finally:
        drop_database(name)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "time_limit(seconds): a longer limit for one test")


@pytest.fixture(autouse=True)
def time_limit(request: pytest.FixtureRequest) -> Iterator[None]:
    """Stops a test after TIME_LIMIT seconds (or its time_limit marker) instead of letting it hang
    (macOS and Linux only)."""
    if not hasattr(signal, "SIGALRM"):
        yield
        return
    marker = request.node.get_closest_marker("time_limit")
    limit = int(marker.args[0]) if marker else TIME_LIMIT

    def on_alarm(signum: int, frame: object) -> None:
        raise TimeoutError(
            f"The test ran for over {limit} s. A request may be waiting for a lock that "
            "another request holds and never releases, or for a database that never answers."
        )

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(limit)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@pytest.fixture(autouse=True)
async def clean(db_url: str, time_limit: None) -> None:
    """Every table empty before each test (the schema stays: the migrations built it once)."""
    conn = await asyncpg.connect(dsn(db_url))
    try:
        tables = await conn.fetch(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
        )
        if tables:
            names = ", ".join(f'"{t["tablename"]}"' for t in tables)
            await conn.execute(f"TRUNCATE {names} RESTART IDENTITY CASCADE")
    finally:
        await conn.close()


async def fetch(db_url: str, query: str, *args: Any) -> list[asyncpg.Record]:
    """Runs SQL on its own connection (not through your app)."""
    conn = await asyncpg.connect(dsn(db_url))
    try:
        return await conn.fetch(query, *args)
    finally:
        await conn.close()


def make_settings(db_url: str, **overrides: Any) -> Any:
    """Your Settings with the test values. Values your Settings doesn't have are left out."""
    from app.core.config import Settings

    values: dict[str, Any] = {"database_url": db_url, "jwt_secret": JWT_SECRET, **overrides}
    known = Settings.model_fields
    return Settings(**{k: v for k, v in values.items() if k in known})


@pytest.fixture
def provider() -> FakeGitHub:
    """A strict fake of GitHub (OAuth endpoints and API), in-process."""
    return FakeGitHub(client_id=CLIENT_ID, client_secret=CLIENT_SECRET, redirect_uri=REDIRECT_URI)


def make_api(db_url: str, http: httpx.AsyncClient, **overrides: Any) -> Any:
    from app.main import create_app

    return create_app(make_settings(db_url, **{**OAUTH_SETTINGS, **overrides}), http_client=http)


@pytest.fixture
async def api(db_url: str, provider: FakeGitHub) -> AsyncIterator[Any]:
    """The app with its lifespan running; its HTTP client talks to the fake provider."""
    async with httpx.AsyncClient(transport=provider.transport) as http:
        app = make_api(db_url, http)
        async with app.router.lifespan_context(app):
            yield app


def browser(app: Any, client_ip: str = "127.0.0.1") -> AsyncClient:
    """A new client with its own cookie jar. HTTPS, so Secure cookies are kept and sent.

    Errors your code doesn't handle come back as the 500 a real client would get."""
    transport = ASGITransport(app=app, raise_app_exceptions=False, client=(client_ip, 50000))
    return AsyncClient(transport=transport, base_url=SITE)


@pytest.fixture
async def client(api: Any) -> AsyncIterator[AsyncClient]:
    async with browser(api) as c:
        yield c


def free_port() -> int:
    """A TCP port nothing listens on (connections to it are refused)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def subprocess_env(**values: str) -> dict[str, str]:
    """A clean environment for `python -m app`: no DATABASE_URL etc. from your shell."""
    env = {k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "SYSTEMROOT", "TMPDIR"}}
    env["PYTHONPATH"] = str(TASK_DIR)
    env["PYTHONUNBUFFERED"] = "1"
    env.update(values)
    return env


PYTHON = sys.executable


def assert_problem(r: Any, status: int) -> dict[str, Any]:
    """An RFC 9457 problem with this status. Returns the body."""
    assert r.status_code == status, f"expected {status}, got {r.status_code}: {r.text}"
    content_type = r.headers.get("content-type", "")
    assert content_type.split(";")[0].strip() == PROBLEM_JSON, (
        f"errors are problem details: Content-Type {PROBLEM_JSON}, got {content_type!r}"
    )
    body = r.json()
    for key in ("type", "title", "status", "detail"):
        assert key in body, f"a problem has {key!r}: {body}"
    assert body["status"] == status, body
    assert isinstance(body["type"], str) and body["type"].startswith(PROBLEM_BASE), (
        f"a problem's type is {PROBLEM_BASE}<slug>, never about:blank: {body}"
    )
    assert body["type"].removeprefix(PROBLEM_BASE) in PROBLEM_SLUGS, (
        f"{body['type']!r} is not one of Ticketly's problem types"
    )
    assert isinstance(body["title"], str) and body["title"], body
    assert isinstance(body["detail"], str), body
    assert "Traceback" not in r.text, "never send a stack trace to the client"
    return body


async def sqlstate(db_url: str, query: str, *args: Any) -> str | None:
    """Runs one statement; returns the SQLSTATE of the error it raises, or None if it worked.

    23505 unique_violation, 23503 foreign_key_violation, 23502 not_null_violation,
    23514 check_violation."""
    conn = await asyncpg.connect(dsn(db_url))
    try:
        await conn.execute(query, *args)
        return None
    except asyncpg.PostgresError as e:
        return e.sqlstate
    finally:
        await conn.close()


# ---------------------------------------------------------------------------------------- users


async def create_user(db_url: str, email: str, role: str = "organiser") -> str:
    """A user row made with SQL (milestone 3 adds sign-up). Returns the id as text."""
    [row] = await fetch(
        db_url,
        "INSERT INTO users (email, role, password_hash) VALUES ($1, $2, NULL) RETURNING id::text",
        email,
        role,
    )
    return row["id"]


def access_token(user_id: str, *, issued: datetime | None = None, minutes: int = 15) -> str:
    """An access token as the contract describes it: HS256, sub, iss, aud, iat, exp."""
    from app.core.config import Settings

    fields = Settings.model_fields
    now = issued or datetime.now(UTC)
    claims = {
        "sub": user_id,
        "iss": fields["jwt_issuer"].default,
        "aud": fields["jwt_audience"].default,
        "iat": now,
        "exp": now + timedelta(minutes=minutes),
    }
    return jwt.encode(claims, JWT_SECRET, algorithm="HS256")


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def organiser(db_url: str, email: str = "olu@example.com") -> dict[str, str]:
    """Headers of a new organiser."""
    return bearer(access_token(await create_user(db_url, email, "organiser")))


async def buyer(db_url: str, email: str = "bea@example.com") -> dict[str, str]:
    return bearer(access_token(await create_user(db_url, email, "buyer")))


# --------------------------------------------------------------------------------------- events


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def days_ahead(days: float) -> str:
    return iso(datetime.now(UTC) + timedelta(days=days))


SECTIONS = [
    {"name": "Stalls", "rows": ["A", "B"], "seatsPerRow": 3, "priceCents": 4500},
    {"name": "Balcony", "rows": ["C"], "seatsPerRow": 2, "priceCents": 2500},
]


async def make_venue(client: AsyncClient, headers: dict[str, str], **body: Any) -> dict[str, Any]:
    r = await client.post(
        "/venues", json={"name": "Blue Hall", "city": "Pune", **body}, headers=headers
    )
    assert r.status_code == 201, f"POST /venues: {r.status_code} {r.text}"
    return r.json()


async def make_event(
    client: AsyncClient,
    headers: dict[str, str],
    venue_id: str | None = None,
    *,
    title: str = "Rock Night",
    starts_at: str | None = None,
    sections: list[dict[str, Any]] | None = None,
    publish: bool = False,
) -> dict[str, Any]:
    """A draft event (with seats if `sections`), published if `publish`."""
    if venue_id is None:
        venue_id = (await make_venue(client, headers))["id"]
    body = {"venueId": venue_id, "title": title, "startsAt": starts_at or days_ahead(30)}
    r = await client.post("/events", json=body, headers=headers)
    assert r.status_code == 201, f"POST /events: {r.status_code} {r.text}"
    created = r.json()
    if sections:
        r = await client.post(
            f"/events/{created['id']}/seats", json={"sections": sections}, headers=headers
        )
        assert r.status_code == 201, f"POST /events/{{id}}/seats: {r.status_code} {r.text}"
    if publish:
        r = await client.post(f"/events/{created['id']}/publish", headers=headers)
        assert r.status_code == 200, f"publish: {r.status_code} {r.text}"
        created = r.json()
    return created


async def all_seats(
    client: AsyncClient, event_id: str, headers: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    r = await client.get(f"/events/{event_id}/seats", params={"limit": 1000}, headers=headers or {})
    assert r.status_code == 200, f"GET seats: {r.status_code} {r.text}"
    return r.json()["items"]


# -------------------------------------------------------------------------------------- queries


def app_engine(app: Any) -> AsyncEngine:
    engine = getattr(app.state, "engine", None)
    assert isinstance(engine, AsyncEngine), "the lifespan keeps the AsyncEngine on app.state.engine"
    return engine


class QueryCounter:
    """Counts the SQL statements an engine sends (SQLAlchemy's before_cursor_execute event)."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.target = engine.sync_engine
        self.statements: list[str] = []

    def _record(self, conn, cursor, statement, parameters, context, executemany) -> None:  # type: ignore[no-untyped-def]
        self.statements.append(" ".join(statement.split()))

    def __enter__(self) -> "QueryCounter":
        event.listen(self.target, "before_cursor_execute", self._record)
        return self

    def __exit__(self, *exc: object) -> None:
        event.remove(self.target, "before_cursor_execute", self._record)

    @property
    def queries(self) -> list[str]:
        """Statements that read or write data (not BEGIN, COMMIT or the pool's ping)."""
        return [
            s
            for s in self.statements
            if s.split()[0].upper() in {"SELECT", "INSERT", "UPDATE", "DELETE", "WITH"}
            and s.upper() != "SELECT 1"
        ]

    def report(self) -> str:
        return "\n".join(f"  {i + 1}. {s[:160]}" for i, s in enumerate(self.queries))


# ----------------------------------------------------------------------------------------- auth


async def signup(client: AsyncClient, email: str, role: str = "buyer") -> dict[str, Any]:
    r = await client.post("/auth/signup", json={"email": email, "password": PASSWORD, "role": role})
    assert r.status_code == 201, f"POST /auth/signup: {r.status_code} {r.text}"
    return r.json()


async def login(client: AsyncClient, email: str, password: str = PASSWORD) -> Response:
    return await client.post("/auth/login", json={"email": email, "password": password})


async def login_headers(client: AsyncClient, email: str) -> dict[str, str]:
    r = await login(client, email)
    assert r.status_code == 200, f"POST /auth/login: {r.status_code} {r.text}"
    return bearer(r.json()["accessToken"])


async def member(app: Any, email: str, role: str) -> dict[str, str]:
    """Signs up and logs in through the API (its own browser). Returns the Bearer headers."""
    async with browser(app) as c:
        await signup(c, email, role)
        return await login_headers(c, email)


def refresh_cookie(client: AsyncClient) -> str | None:
    return client.cookies.get("refresh_token", domain="ticketly.test", path="/auth")


def set_cookie_headers(r: Response) -> list[str]:
    return r.headers.get_list("set-cookie")


def sha256_hex(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def database_text(db_url: str) -> str:
    """Every row of every table, as JSON text: to prove a value is stored nowhere."""
    conn = await asyncpg.connect(dsn(db_url))
    try:
        tables = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
        )
        parts = []
        for t in tables:
            rows = await conn.fetch(f'SELECT row_to_json(x)::text AS j FROM "{t["tablename"]}" x')
            parts.extend(r["j"] for r in rows)
        return "\n".join(parts)
    finally:
        await conn.close()


# ---------------------------------------------------------------------------------------- oauth


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query, keep_blank_values=True).items()}


def site_path(url: str) -> str:
    """The provider redirects to the full redirect_uri; the browser requests its path + query."""
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}" == SITE, url
    return f"{parts.path}?{parts.query}"


async def start(client: AsyncClient, return_to: str | None = "/", link: bool = False) -> str:
    """GET /auth/oauth/github/start; returns the provider URL it redirects to."""
    params: dict[str, str] = {}
    if return_to is not None:
        params["returnTo"] = return_to
    if link:
        params["link"] = "true"
    r = await client.get("/auth/oauth/github/start", params=params)
    assert r.status_code in (302, 303, 307), f"/auth/oauth/github/start: {r.status_code} {r.text}"
    return r.headers["location"]


async def oauth_login(
    client: AsyncClient,
    provider: FakeGitHub,
    github_id: int = 1001,
    email: str | None = "kim@example.com",
    verified: bool = True,
    return_to: str | None = "/",
    link: bool = False,
) -> Response:
    """The whole "Sign in with GitHub" in one browser. Returns the callback's response."""
    provider.login_as(github_id, email, verified)
    callback = provider.approve(await start(client, return_to, link))
    return await client.get(site_path(callback))


def assert_redirect(r: Response, location: str) -> None:
    assert r.status_code in (302, 303), f"the callback must redirect, got {r.status_code} {r.text}"
    assert r.headers["location"] == location, (
        f"expected a redirect to {location}, got {r.headers['location']!r}"
    )


def assert_failed(r: Response, reason: str = "failed", page: str = "/login") -> None:
    assert_redirect(r, f"{page}?error={reason}")
    cookies = " ".join(set_cookie_headers(r)).replace('refresh_token=""', "")
    assert "refresh_token=" not in cookies, "a failed sign-in must not set a refresh token"


def assert_same_site(location: str) -> None:
    """A Location that every browser resolves to this site."""
    assert location.startswith("/") and not location.startswith("//"), location
    assert "\\" not in location, location
    assert not any(ch.isspace() or ord(ch) < 0x20 for ch in location), repr(location)
    resolved = urlsplit(urljoin(SITE + "/", location))
    assert f"{resolved.scheme}://{resolved.netloc}" == SITE, f"{location!r} leaves the site"


# ------------------------------------------------------------------------------------- checkout


async def event_on_sale(
    client: AsyncClient, db_url: str, sections: list[dict[str, Any]] | None = None
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A published event with seats (SECTIONS by default: 8 seats). Returns (event, seats)."""
    olu = await organiser(db_url, f"olu-{secrets.token_hex(3)}@example.com")
    event = await make_event(client, olu, sections=sections or SECTIONS, publish=True)
    return event, await all_seats(client, event["id"])


async def hold(
    client: AsyncClient, headers: dict[str, str], event_id: str, seat_ids: list[str]
) -> Response:
    return await client.post(
        f"/events/{event_id}/holds", json={"seatIds": seat_ids}, headers=headers
    )


async def checkout(
    client: AsyncClient, headers: dict[str, str], hold_id: str, key: str | None = None
) -> Response:
    key = key or secrets.token_urlsafe(16)
    return await client.post(
        "/checkout", json={"holdId": hold_id}, headers={**headers, "Idempotency-Key": key}
    )


async def statuses(client: AsyncClient, event_id: str) -> dict[str, str]:
    """Each seat's status on the public seat map: available, held or sold."""
    return {s["id"]: s["status"] for s in await all_seats(client, event_id)}


async def expire_hold(db_url: str, hold_id: str) -> None:
    """Moves a hold's expires_at into the past, as if HOLD_MINUTES had gone by."""
    await fetch(
        db_url,
        "UPDATE holds SET expires_at = now() - interval '1 minute' WHERE id::text = $1",
        hold_id,
    )


async def count(db_url: str, table: str) -> int:
    return (await fetch(db_url, f'SELECT count(*) AS n FROM "{table}"'))[0]["n"]


async def tickets_table(db_url: str) -> str:
    """Your table of sold seats: order_items or tickets."""
    rows = await fetch(
        db_url,
        "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' "
        "AND column_name = 'seat_id' AND table_name IN ('order_items', 'tickets')",
    )
    names = sorted({r["table_name"] for r in rows})
    assert len(names) == 1, f"expected one table of sold seats (order_items or tickets): {names}"
    return names[0]


async def sold_seat_ids(db_url: str) -> list[str]:
    """Every sold seat id, once per ticket (a seat sold twice appears twice)."""
    table = await tickets_table(db_url)
    rows = await fetch(db_url, f'SELECT seat_id::text AS s FROM "{table}" ORDER BY seat_id')
    return [r["s"] for r in rows]


@contextlib.contextmanager
def app_server(db_url: str, workdir: Path) -> Iterator[str]:
    """Your app as a real server process (`python -m app`) on a free port. Yields its base URL.

    Two of these on one database are two workers: nothing in one process's memory (a dict, an
    asyncio.Lock) is shared with the other, only the database is."""
    workdir.mkdir(parents=True, exist_ok=True)
    port = free_port()
    env = subprocess_env(
        DATABASE_URL=db_url,
        JWT_SECRET=JWT_SECRET,
        HOST="127.0.0.1",
        PORT=str(port),
        LOG_LEVEL="WARNING",
    )
    log = open(workdir / "server.log", "w")
    proc = subprocess.Popen(
        [PYTHON, "-m", "app"], cwd=workdir, env=env, stdout=log, stderr=subprocess.STDOUT
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 60
        while True:
            if proc.poll() is not None:
                pytest.fail(
                    f"`python -m app` exited ({proc.returncode}): "
                    f"{(workdir / 'server.log').read_text()[-2000:]}",
                    pytrace=False,
                )
            try:
                if httpx.get(f"{base}/healthz", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if time.monotonic() > deadline:
                pytest.fail(f"`python -m app` didn't answer on {base} within 60 s", pytrace=False)
            time.sleep(0.1)
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        log.close()


# --------------------------------------------------------------- Docker (as module 10)

# ------------------------------------------------------------------ files


def read_task_file(name: str) -> str:
    path = TASK_DIR / name
    if not path.exists():
        pytest.fail(f"tasks/{TASK_DIR.name}/{name} is missing", pytrace=False)
    return path.read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def dockerfile() -> Dockerfile:
    parsed = parse_dockerfile(read_task_file("Dockerfile"))
    if not parsed.stages:
        pytest.fail("The Dockerfile has no FROM", pytrace=False)
    return parsed


@pytest.fixture(scope="session")
def dockerignore() -> list[str]:
    return read_dockerignore(read_task_file(".dockerignore"))


class ComposeLoader(yaml.SafeLoader):
    """safe_load with merge keys (`<<: *app`), but YAML 1.2 booleans as Compose reads them:
    `no`, `yes`, `on`, `off` stay strings (`restart: no`); only true/false are booleans."""


ComposeLoader.yaml_implicit_resolvers = {
    key: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:bool"]
    for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
ComposeLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)


@pytest.fixture(scope="session")
def compose() -> dict[str, Any]:
    try:
        # safe_load understands anchors and merge keys (`<<: *app`), as Compose does.
        data = yaml.load(read_task_file("compose.yaml"), Loader=ComposeLoader)
    except yaml.YAMLError as e:
        pytest.fail(f"compose.yaml is not valid YAML: {e}", pytrace=False)
    if not isinstance(data, dict) or not isinstance(data.get("services"), dict):
        pytest.fail("compose.yaml needs a `services:` map", pytrace=False)
    return data


def final_cmd(df: Dockerfile) -> list[str] | None:
    """The exec-form argv the container runs (the last ENTRYPOINT + the last CMD, inherited from
    the stages it is built FROM too); None when the one that counts is in shell form."""
    entry: list[str] | None = []
    cmd: list[str] | None = None
    has_cmd = False
    for ins in df.chain_instructions(df.final()):
        if ins.keyword == "ENTRYPOINT":
            entry = ins.exec_form
        elif ins.keyword == "CMD":
            cmd, has_cmd = ins.exec_form, True
    if entry is None or (has_cmd and cmd is None):
        return None
    if not has_cmd and not entry:
        return None
    return [*entry, *(cmd or [])]


def cmd_problems(argv: list[str]) -> list[str]:
    """What is wrong with the command the app container runs (Dockerfile CMD or compose command)."""
    from pathlib import PurePosixPath

    text = " ".join(argv)
    if not argv:
        return ["no command"]
    if PurePosixPath(argv[0]).name in ("tini", "dumb-init", "docker-init"):
        return [
            f"ENTRYPOINT {argv[0]}: compose already starts an init (init: true); start uvicorn "
            "itself"
        ]
    problems = []
    if "--reload" in argv:
        problems.append("--reload is for development: it watches files and restarts")
    if re.search(r"\bfastapi\s+dev\b", text):
        problems.append("`fastapi dev` is the development server")
    if re.search(r"\bfastapi\s+run\b", text):
        problems.append(
            "`fastapi run` has no option for the graceful shutdown timeout. Start uvicorn "
            "directly: "
            '["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", '
            '"--port", "8000", "--timeout-graceful-shutdown", "5"]'
        )
    if problems:
        return problems
    program = PurePosixPath(argv[0]).name
    module = argv[:3] if len(argv) >= 3 else []
    if not (
        program == "uvicorn"
        or (
            module
            and PurePosixPath(module[0]).name.startswith("python")
            and module[1:] == ["-m", "uvicorn"]
        )
    ):
        problems.append(f"the container should start uvicorn itself (PID 1), not {argv[0]!r}")
    if "alembic" in text:
        problems.append(
            "don't migrate in the app's command: every instance would migrate at startup. The "
            "migrate service does it once."
        )
    if "app.main:create_app" not in argv or "--factory" not in argv:
        problems.append("Uvicorn serves the app factory: --factory app.main:create_app")
    if flag_value(argv, "--host") != "0.0.0.0":
        problems.append(
            "--host 0.0.0.0: Uvicorn's default 127.0.0.1 can't be reached from outside the "
            "container"
        )
    if flag_value(argv, "--port") != APP_PORT:
        problems.append(f"--port {APP_PORT}")
    timeout = flag_value(argv, "--timeout-graceful-shutdown")
    if timeout is None or not timeout.isdigit() or int(timeout) < 1:
        problems.append(
            "add --timeout-graceful-shutdown <seconds>: without it Uvicorn waits forever for a "
            "stuck request, until the platform's SIGKILL"
        )
    if flag_value(argv, "--workers") not in (None, "1"):
        problems.append("one process per container: scale with more containers, not --workers")
    return problems


def flag_value(argv: list[str], flag: str) -> str | None:
    for i, a in enumerate(argv):
        if a == flag and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(flag + "="):
            return a.split("=", 1)[1]
    return None


# ------------------------------------------------------------------ database


def venv_env(**extra: str) -> dict[str, str]:
    """The environment for a command the container would run: this venv's bin first on PATH."""
    bin_dir = str(Path(sys.executable).parent)
    env = {**os.environ, **extra}
    env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
    return env


def run_migrations(url: str, argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=TASK_DIR,
        env=venv_env(DATABASE_URL=url),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


async def get(url: str, timeout: float = 10.0) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await client.get(url)


class Server:
    def __init__(self, proc: subprocess.Popen[bytes], url: str, marker: Path, log: Path) -> None:
        self.proc, self.url, self.marker, self.log = proc, url, marker, log

    def output(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")[-3000:]

    def disposals(self) -> list[str]:
        if not self.marker.exists():
            return []
        return [x for x in self.marker.read_text(encoding="utf-8").splitlines() if x]

    async def wait_exit(self, timeout: float) -> int | None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                return self.proc.returncode
            await asyncio.sleep(0.02)
        return self.proc.poll()


@pytest.fixture
def start_server(tmp_path: Path) -> Iterator[Callable[..., Awaitable[Server]]]:
    """Starts `python launcher.py <uvicorn arguments>` and kills it at the end if still running."""
    started: list[Server] = []

    async def start(uvicorn_args: list[str], env: dict[str, str]) -> Server:
        port = free_port()
        marker = tmp_path / f"dispose-{port}.txt"
        log = tmp_path / f"server-{port}.log"
        with log.open("wb") as out:
            proc = subprocess.Popen(
                [sys.executable, str(TASK_DIR / "launcher.py"), *uvicorn_args, "--port", str(port)],
                cwd=TASK_DIR,
                env=venv_env(SHUTDOWN_MARKER=str(marker), PYTHONUNBUFFERED="1", **env),
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        server = Server(proc, f"http://127.0.0.1:{port}", marker, log)
        started.append(server)
        end = time.monotonic() + 45
        while time.monotonic() < end:
            if proc.poll() is not None:
                pytest.fail(f"The app exited while starting:\n{server.output()}", pytrace=False)
            try:
                if (await get(f"{server.url}/healthz", timeout=1)).status_code == 200:
                    return server
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.05)
        pytest.fail(
            f"The app didn't answer /healthz within 45 s:\n{server.output()}", pytrace=False
        )

    yield start
    for server in started:
        if server.proc.poll() is None:
            server.proc.kill()
            server.proc.wait(timeout=5)
