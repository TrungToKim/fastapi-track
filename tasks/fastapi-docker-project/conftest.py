"""Test helpers for fastapi-docker-project. You don't need to change this file.

- The Dockerfile, .dockerignore and compose.yaml are checked by parsing them (docker_rules.py,
  PyYAML): no Docker needed, nothing is built.
- The app is checked against PostgreSQL: run `docker compose up -d --wait` in the repo folder
  (port 5434), or point DATABASE_URL (environment or `.env`) at another server. The tests create
  databases of their own (`devtrail_test_<random>`) and drop them at the end.
- The shutdown test starts the app with the command from your Dockerfile's CMD and sends it SIGTERM
  (skipped on Windows, which has no SIGTERM).
"""

import asyncio
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
import yaml
from docker_rules import Dockerfile, parse_dockerfile, read_dockerignore
from httpx import ASGITransport, AsyncClient
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine

TASK_DIR = Path(__file__).parent
DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
APP_PORT = "8000"
START_HINT = (
    "Start it with `docker compose up -d --wait` in the repo folder, "
    "or set DATABASE_URL (environment or .env) to a PostgreSQL you can reach."
)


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
            '["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", '
            '"--timeout-graceful-shutdown", "5"]'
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
    if "app.main:app" not in argv:
        problems.append("Uvicorn serves app.main:app")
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


class _TestEnv(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = DEFAULT_URL


def server_url() -> URL:
    return make_url(_TestEnv().database_url)


def dsn(url: URL | str) -> str:
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


async def _admin_async(statement: str) -> None:
    conn = await asyncpg.connect(dsn(server_url()), timeout=5)
    try:
        await conn.execute(statement)
    finally:
        await conn.close()


def _admin(statement: str) -> None:
    """Runs one statement on its own event loop, in a thread (tests already run inside a loop)."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(asyncio.run, _admin_async(statement)).result()


@pytest.fixture
def new_db() -> Iterator[Callable[[], str]]:
    """new_db() creates an empty database and returns its URL; all are dropped at the end."""
    names: list[str] = []

    def create() -> str:
        name = f"devtrail_test_{secrets.token_hex(4)}"
        try:
            _admin(f'CREATE DATABASE "{name}"')
        except (OSError, asyncpg.PostgresError, TimeoutError) as e:
            where = server_url().render_as_string(hide_password=True)
            pytest.fail(f"Can't reach PostgreSQL at {where} ({e}). {START_HINT}", pytrace=False)
        names.append(name)
        return server_url().set(database=name).render_as_string(hide_password=False)

    yield create
    for name in names:
        _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


async def fetchval(url: str, query: str) -> Any:
    conn = await asyncpg.connect(dsn(url))
    try:
        return await conn.fetchval(query)
    finally:
        await conn.close()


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


class Running:
    def __init__(self, app: Any, client: AsyncClient) -> None:
        self.app = app
        self.client = client

    @property
    def engine(self) -> AsyncEngine:
        engine = getattr(self.app.state, "engine", None)
        assert isinstance(engine, AsyncEngine), "the lifespan keeps the engine on app.state.engine"
        return engine


@pytest.fixture
async def running() -> AsyncIterator[Callable[..., Awaitable[Running]]]:
    stack: list[Any] = []

    async def start(database_url: str, **settings: Any) -> Running:
        from app.config import Settings
        from app.main import create_app

        app = create_app(Settings(database_url=database_url, **settings))
        lifespan = app.router.lifespan_context(app)
        try:
            await asyncio.wait_for(lifespan.__aenter__(), 10)
        except TimeoutError:
            pytest.fail(
                "The app's startup took over 10 s with a database that doesn't answer. The "
                "lifespan should not talk to the database (no create_all, no migrations).",
                pytrace=False,
            )
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        stack.append((lifespan, client))
        return Running(app, client)

    yield start
    for lifespan, client in reversed(stack):
        await client.aclose()
        await lifespan.__aexit__(None, None, None)


def closed_port_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return f"postgresql+asyncpg://tickets:hunter2-db-password@127.0.0.1:{port}/tickets"


@pytest.fixture
def black_hole_url() -> Iterator[str]:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(64)
    try:
        yield f"postgresql+asyncpg://tickets:x@127.0.0.1:{s.getsockname()[1]}/tickets"
    finally:
        s.close()


@pytest.fixture(autouse=True)
def time_limit() -> Iterator[None]:
    if not hasattr(signal, "SIGALRM"):
        yield
        return

    def on_alarm(signum: int, frame: object) -> None:
        raise TimeoutError("The test ran for over 60 s.")

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(60)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


# ------------------------------------------------------------------ a real process


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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
    for server in started:
        if server.proc.poll() is None:
            server.proc.kill()
            server.proc.wait(timeout=5)
