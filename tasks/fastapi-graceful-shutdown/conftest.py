"""Test helpers for fastapi-graceful-shutdown. You don't need to change this file.

The tests need PostgreSQL: run `docker compose up -d --wait` in the repo folder (port 5434), or
point DATABASE_URL (environment or `.env`) at another server. They create a database of their own
(`devtrail_test_<random>`) and drop it at the end.

Each test starts your app as a real process (`python launcher.py`, which calls `app.server.main()`),
sends it SIGTERM like `docker stop` does, and watches what happens. Windows has no SIGTERM, so the
tests are skipped there.
"""

import asyncio
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import httpx
import pytest
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

TASK_DIR = Path(__file__).parent
DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
DRAIN_SECONDS = 1.0
SHUTDOWN_TIMEOUT = 3
START_HINT = (
    "Start it with `docker compose up -d --wait` in the repo folder, "
    "or set DATABASE_URL (environment or .env) to a PostgreSQL you can reach."
)


class _TestEnv(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = DEFAULT_URL


def server_url() -> URL:
    return make_url(_TestEnv().database_url)


def dsn(url: URL | str) -> str:
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


async def _admin(statement: str) -> None:
    conn = await asyncpg.connect(dsn(server_url()), timeout=5)
    try:
        await conn.execute(statement)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def db_url() -> Iterator[str]:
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
    """Stops a test after 60 s instead of letting it hang."""

    def on_alarm(signum: int, frame: object) -> None:
        raise TimeoutError("The test ran for over 60 s.")

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(60)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class Server:
    proc: subprocess.Popen[bytes]
    url: str
    db_url: str
    marker: Path
    log: Path

    def sigterm(self) -> float:
        """Sends SIGTERM; returns the time it was sent (time.monotonic())."""
        self.proc.send_signal(signal.SIGTERM)
        return time.monotonic()

    async def wait_exit(self, timeout: float) -> int | None:
        """The exit status, or None when the process is still running after `timeout` seconds."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            code = self.proc.poll()
            if code is not None:
                return code
            await asyncio.sleep(0.02)
        return self.proc.poll()

    def output(self) -> str:
        text = self.log.read_text(encoding="utf-8", errors="replace")
        return text[-3000:]

    def disposals(self) -> list[str]:
        if not self.marker.exists():
            return []
        return [line for line in self.marker.read_text(encoding="utf-8").splitlines() if line]

    async def query_running(self, fragment: str, timeout: float = 5.0) -> None:
        """Waits until the database runs a query containing `fragment` (sent by the app)."""
        conn = await asyncpg.connect(dsn(self.db_url))
        try:
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                n = await conn.fetchval(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND state = 'active' AND query LIKE $1 AND pid <> pg_backend_pid()",
                    f"%{fragment}%",
                )
                if n:
                    return
                await asyncio.sleep(0.01)
        finally:
            await conn.close()
        raise AssertionError(f"The request never reached the database.\n{self.output()}")


async def get(url: str, timeout: float = 10.0) -> httpx.Response:
    """One request on a new connection (as a load balancer's probe would open)."""
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await client.get(url)


@pytest.fixture
def start_server(db_url: str, tmp_path: Path) -> Iterator[Callable[..., Awaitable[Server]]]:
    started: list[Server] = []

    async def start(**env: str) -> Server:
        port = free_port()
        marker = tmp_path / f"dispose-{port}.txt"
        log = tmp_path / f"server-{port}.log"
        full_env = {
            **os.environ,
            "DATABASE_URL": db_url,
            "HOST": "127.0.0.1",
            "PORT": str(port),
            "DRAIN_SECONDS": str(DRAIN_SECONDS),
            "SHUTDOWN_TIMEOUT": str(SHUTDOWN_TIMEOUT),
            "SHUTDOWN_MARKER": str(marker),
            "PYTHONUNBUFFERED": "1",
            **env,
        }
        with log.open("wb") as out:
            proc = subprocess.Popen(
                [sys.executable, str(TASK_DIR / "launcher.py")],
                cwd=TASK_DIR,
                env=full_env,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,  # Ctrl+C in the terminal doesn't reach it
            )
        server = Server(proc, f"http://127.0.0.1:{port}", db_url, marker, log)
        started.append(server)
        end = time.monotonic() + 20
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
            f"The app didn't answer /healthz within 20 s:\n{server.output()}", pytrace=False
        )

    yield start
    for server in started:  # only the processes these tests started
        if server.proc.poll() is None:
            server.proc.kill()
            server.proc.wait(timeout=5)


ok_exit_codes = (0, -signal.SIGTERM) if sys.platform != "win32" else (0,)


def exit_text(code: int | None) -> str:
    if code is None:
        return "still running"
    if code < 0:
        return f"killed by signal {signal.Signals(-code).name}"
    return f"exit code {code}"
