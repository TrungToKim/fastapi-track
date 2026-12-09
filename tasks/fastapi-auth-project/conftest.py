"""Test helpers for fastapi-auth-project. You don't need to change this file.

The tests need PostgreSQL: run `docker compose up -d --wait` in the repo folder (port 5434), or
point DATABASE_URL (environment or `.env`) at another server. They create a database of their own
(`devtrail_test_<random>`) and drop it at the end, so the data in your `devtrail` database is never
touched.
"""

import asyncio
import hashlib
import re
import secrets
import signal
from collections.abc import AsyncIterator, Iterable, Iterator
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import asyncpg
import httpx
import pytest
from fake_oidc import AUTHORIZE_URL, ISSUER, JWKS_URL, TOKEN_URL, FakeOIDC
from httpx import ASGITransport, AsyncClient, Response
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
TIME_LIMIT = 20  # seconds per test; every test of the reference solution takes under 2
START_HINT = (
    "Start it with `docker compose up -d --wait` in the repo folder, "
    "or set DATABASE_URL (environment or .env) to a PostgreSQL you can reach."
)
JWT_SECRET = "test-secret-" + "k" * 40
PASSWORD = "correct horse battery"
SITE = "https://tickets.test"
CLIENT_ID = "tickets-test"
CLIENT_SECRET = "client-secret-" + "s" * 30
REDIRECT_URI = f"{SITE}/auth/oidc/callback"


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


@pytest.fixture(scope="session")
def db_url() -> Iterator[str]:
    """A fresh database for this test run, dropped at the end."""
    name = f"devtrail_test_{secrets.token_hex(4)}"
    try:
        asyncio.run(_admin(f'CREATE DATABASE "{name}"'))
    except (OSError, asyncpg.PostgresError, TimeoutError) as e:
        where = server_url().render_as_string(hide_password=True)
        pytest.fail(f"Can't reach PostgreSQL at {where} ({e}). {START_HINT}", pytrace=False)
    try:
        yield server_url().set(database=name).render_as_string(hide_password=False)
    finally:
        asyncio.run(_admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture(autouse=True)
def time_limit() -> Iterator[None]:
    """Stops a test after TIME_LIMIT seconds instead of letting it hang (macOS and Linux only)."""
    if not hasattr(signal, "SIGALRM"):
        yield
        return

    def on_alarm(signum: int, frame: object) -> None:
        raise TimeoutError(
            f"The test ran for over {TIME_LIMIT} s. A transaction may be waiting for a lock that "
            "another request holds and never releases: close every session."
        )

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(TIME_LIMIT)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@pytest.fixture(autouse=True)
async def schema(db_url: str, time_limit: None) -> None:
    """Empty tables built from the models (Base.metadata) before every test."""
    from app.models import Base

    engine = create_async_engine(db_url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.exec_driver_sql(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )
            await conn.exec_driver_sql("DROP SCHEMA public CASCADE")
            await conn.exec_driver_sql("CREATE SCHEMA public")
            await conn.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()


def make_settings(db_url: str, **overrides: Any):
    from app.core.config import Settings

    values: dict[str, Any] = {
        "database_url": db_url,
        "jwt_secret": JWT_SECRET,
        "oidc_issuer": ISSUER,
        "oidc_authorization_endpoint": AUTHORIZE_URL,
        "oidc_token_endpoint": TOKEN_URL,
        "oidc_jwks_uri": JWKS_URL,
        "oidc_client_id": CLIENT_ID,
        "oidc_client_secret": CLIENT_SECRET,
        "oidc_redirect_uri": REDIRECT_URI,
    }
    return Settings(**{**values, **overrides})


@pytest.fixture
def provider() -> FakeOIDC:
    return FakeOIDC(client_id=CLIENT_ID, client_secret=CLIENT_SECRET, redirect_uri=REDIRECT_URI)


@pytest.fixture
async def api(db_url: str, provider: FakeOIDC) -> AsyncIterator[Any]:
    """The app with its lifespan running; its HTTP client talks to the fake provider."""
    from app.main import create_app

    async with httpx.AsyncClient(transport=provider.transport) as http:
        app = create_app(make_settings(db_url), http_client=http)
        async with app.router.lifespan_context(app):
            yield app


def browser(api: Any) -> AsyncClient:
    """A new browser: its own cookie jar. HTTPS, so Secure cookies are kept and sent."""
    return AsyncClient(transport=ASGITransport(app=api), base_url=SITE)


@pytest.fixture
async def client(api) -> AsyncIterator[AsyncClient]:
    async with browser(api) as c:
        yield c


async def fetch(db_url: str, query: str, *args: Any) -> list[asyncpg.Record]:
    """Runs SQL on its own connection (not through your app)."""
    conn = await asyncpg.connect(dsn(db_url))
    try:
        return await conn.fetch(query, *args)
    finally:
        await conn.close()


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


def sha256_hex(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def error_code(r: Response) -> str | None:
    try:
        return r.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None


def challenge_params(header: str) -> dict[str, str]:
    """The parameters of a `WWW-Authenticate: Bearer k="v", k2="v2"` header."""
    assert header.startswith("Bearer"), f"WWW-Authenticate must start with Bearer, got {header!r}"
    return dict(re.findall(r'([a-z_]+)="([^"]*)"', header))


def token_for(api: Any, user_id: int, scopes: Iterable[str]) -> str:
    """An access token with exactly these scopes, made by your create_access_token."""
    from app.core.security import create_access_token

    return create_access_token(api.state.settings, user_id, scopes)


async def signup(client: AsyncClient, email: str = "ana@example.com", role: str = "buyer") -> int:
    r = await client.post("/auth/signup", json={"email": email, "password": PASSWORD, "role": role})
    assert r.status_code == 201, f"signup: {r.status_code} {r.text}"
    return r.json()["id"]


async def password_login(
    client: AsyncClient, email: str = "ana@example.com", scope: str | None = None
) -> Response:
    data = {"username": email, "password": PASSWORD}
    if scope is not None:
        data["scope"] = scope
    return await client.post("/auth/token", data=data)


async def access_token(client: AsyncClient, email: str = "ana@example.com") -> str:
    r = await password_login(client, email)
    assert r.status_code == 200, f"login: {r.status_code} {r.text}"
    return r.json()["access_token"]


def refresh_cookie(client: AsyncClient) -> str | None:
    return client.cookies.get("refresh_token", domain="tickets.test", path="/auth")


async def refresh(client: AsyncClient) -> Response:
    return await client.post("/auth/refresh")


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query, keep_blank_values=True).items()}


def site_path(url: str) -> str:
    """The provider redirects to the full redirect_uri; the browser requests its path + query."""
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}" == SITE, url
    return f"{parts.path}?{parts.query}"


async def start(client: AsyncClient, return_to: str | None = "/") -> str:
    """GET /auth/oidc/start; returns the provider URL it redirects to."""
    params = {"return_to": return_to} if return_to is not None else {}
    r = await client.get("/auth/oidc/start", params=params)
    assert r.status_code in (302, 303, 307), f"/auth/oidc/start: {r.status_code} {r.text}"
    return r.headers["location"]


async def oidc_login(
    client: AsyncClient,
    provider: FakeOIDC,
    sub: str = "prov-1001",
    email: str | None = "kim@example.com",
    email_verified: bool | None = True,
    return_to: str | None = "/",
) -> Response:
    """The whole "Log in with ..." in one browser. Returns the callback's response."""
    provider.login_as(sub, email, email_verified)
    callback = provider.approve(await start(client, return_to))
    return await client.get(site_path(callback))


def assert_failed(r: Response, reason: str = "failed") -> None:
    assert r.status_code in (302, 303), f"the callback must redirect, got {r.status_code} {r.text}"
    location = r.headers["location"]
    assert location == f"/login?error={reason}", (
        f"expected a redirect to /login?error={reason}, got {location!r}"
    )
    assert "refresh_token=" not in r.headers.get("set-cookie", "").replace(
        'refresh_token=""', ""
    ), "a failed login must not set a refresh token"


def assert_same_site(location: str) -> None:
    """A Location that every browser resolves to this site."""
    assert location.startswith("/") and not location.startswith("//"), location
    assert "\\" not in location, location
    assert not any(ch.isspace() or ord(ch) < 0x20 for ch in location), repr(location)
    resolved = urlsplit(urljoin(SITE + "/", location))
    assert f"{resolved.scheme}://{resolved.netloc}" == SITE, f"{location!r} leaves the site"
