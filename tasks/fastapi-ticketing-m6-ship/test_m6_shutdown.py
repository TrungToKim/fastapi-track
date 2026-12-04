"""`docker stop` on the command your Dockerfile runs: drain, finish, dispose, exit in time.

The app runs with your CMD's Uvicorn arguments (host and port replaced, DRAIN_SECONDS=1), on a
database the compose file's migrate command built.
"""

import asyncio
import signal
import sys
import time
from pathlib import PurePosixPath

import httpx
import pytest
from conftest import (
    JWT_SECRET,
    drop_database,
    final_cmd,
    flag_value,
    get,
    new_database,
    run_migrations,
    server_url,
)
from docker_rules import Dockerfile
from test_m6_compose import command_words, service

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no SIGTERM")
DRAIN = 1.0


def migrate_argv(compose) -> list[str]:  # type: ignore[no-untyped-def]
    words = command_words(service(compose, "migrate").get("command"))
    if not words:
        pytest.fail("the migrate service has no command", pytrace=False)
    return words


def uvicorn_args(df: Dockerfile) -> tuple[list[str], int]:
    argv = final_cmd(df)
    if argv is None or "app.main:create_app" not in argv or "--factory" not in argv:
        pytest.fail(
            "the Dockerfile CMD must run uvicorn --factory app.main:create_app "
            "(see test_m6_dockerfile)"
        )
    timeout = flag_value(argv, "--timeout-graceful-shutdown")
    if timeout is None or not timeout.isdigit():
        pytest.fail("the Dockerfile CMD needs --timeout-graceful-shutdown (see test_dockerfile)")
    start = min(argv.index("app.main:create_app"), argv.index("--factory"))
    if PurePosixPath(argv[0]).name != "uvicorn" and argv[1:3] != ["-m", "uvicorn"]:
        pytest.fail("the Dockerfile CMD must start uvicorn (see test_dockerfile)")
    args: list[str] = []
    rest = argv[start:]
    i = 0
    while i < len(rest):
        if rest[i] in ("--host", "--port"):
            i += 2
            continue
        if rest[i].startswith(("--host=", "--port=")):
            i += 1
            continue
        args.append(rest[i])
        i += 1
    return [*args, "--host", "127.0.0.1"], int(timeout)


@pytest.mark.time_limit(90)
async def test_sigterm_drains_finishes_the_request_and_disposes(
    dockerfile, compose, start_server
) -> None:
    name = await asyncio.to_thread(new_database)
    url = server_url().set(database=name).render_as_string(hide_password=False)
    try:
        await _drain_test(dockerfile, compose, start_server, url)
    finally:
        await asyncio.to_thread(drop_database, name)


async def _drain_test(dockerfile, compose, start_server, url: str) -> None:  # type: ignore[no-untyped-def]
    assert run_migrations(url, migrate_argv(compose)).returncode == 0
    args, timeout = uvicorn_args(dockerfile)
    server = await start_server(
        args, {"DATABASE_URL": url, "JWT_SECRET": JWT_SECRET, "DRAIN_SECONDS": str(DRAIN)}
    )

    request = asyncio.create_task(get(f"{server.url}/__test/sleep?seconds=2", timeout=20))
    await asyncio.sleep(0.4)
    server.proc.send_signal(signal.SIGTERM)
    sent = time.monotonic()
    await asyncio.sleep(0.2)
    try:
        ready = await get(f"{server.url}/readyz")
    except httpx.ConnectError:
        pytest.fail("Right after SIGTERM the app refused connections: there is no drain")
    assert ready.status_code == 503, "readiness must answer 503 as soon as SIGTERM arrives"

    response = await request
    assert response.status_code == 200, "the in-flight request must finish"
    code = await server.wait_exit(DRAIN + timeout + 2.5 - (time.monotonic() - sent))
    assert code is not None, (
        f"still running after the drain and the graceful timeout\n{server.output()}"
    )
    assert code in (0, -signal.SIGTERM), f"exit status {code}\n{server.output()}"
    lines = server.disposals()
    assert lines and lines[-1].endswith("checked_out=0"), (
        f"the lifespan must dispose of the engine after the last request (got {lines})"
    )
