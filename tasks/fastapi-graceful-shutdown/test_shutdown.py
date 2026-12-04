"""SIGTERM like `docker stop`: drain, finish in-flight requests, dispose the engine, exit in time.

Settings in these tests: DRAIN_SECONDS=1, SHUTDOWN_TIMEOUT=3.
"""

import asyncio
import sys
import time

import httpx
import pytest
from conftest import DRAIN_SECONDS, SHUTDOWN_TIMEOUT, exit_text, get, ok_exit_codes

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no SIGTERM")

# From SIGTERM to exit: the drain, then at most the graceful timeout, plus room for a slow machine.
DEADLINE = DRAIN_SECONDS + SHUTDOWN_TIMEOUT + 2.5


def assert_clean_exit(server, code: int | None) -> None:
    assert code is not None, (
        f"The process was still running {DEADLINE:.1f} s after SIGTERM. The platform would SIGKILL "
        f"it. Is timeout_graceful_shutdown passed to uvicorn.run?\n{server.output()}"
    )
    assert code in ok_exit_codes, (
        f"The process ended with {exit_text(code)}. A graceful stop ends with exit code 0, or "
        f"(Uvicorn re-raises the signal after its shutdown) by SIGTERM.\n{server.output()}"
    )


def assert_disposed(server) -> list[str]:
    lines = server.disposals()
    assert lines, (
        "The engine was never disposed. In the lifespan, after `yield` (in a finally), "
        f"`await engine.dispose()`.\n{server.output()}"
    )
    return lines


async def test_readiness_turns_503_at_once_and_liveness_stays_200(start_server) -> None:
    server = await start_server()
    assert (await get(f"{server.url}/readyz")).status_code == 200
    sent = server.sigterm()
    await asyncio.sleep(0.2)
    try:
        ready = await get(f"{server.url}/readyz")
    except httpx.ConnectError:
        pytest.fail(
            "0.2 s after SIGTERM the app refused new connections: Uvicorn stopped at once. Put "
            "your handler in front of Uvicorn's: set lifecycle.draining, keep serving for "
            "drain_seconds, then call Uvicorn's handler."
        )
    assert ready.status_code == 503, (
        f"/readyz must answer 503 as soon as SIGTERM arrives, got {ready.status_code}"
    )
    assert ready.json() == {"status": "not ready", "reason": "draining"}
    live = await get(f"{server.url}/healthz")
    assert live.status_code == 200, "liveness stays 200 during a shutdown: it is not a crash"

    code = await server.wait_exit(DEADLINE)
    took = time.monotonic() - sent
    assert_clean_exit(server, code)
    assert took >= DRAIN_SECONDS - 0.15, (
        f"The process exited {took:.2f} s after SIGTERM, before the {DRAIN_SECONDS} s drain ended"
    )
    assert took <= DRAIN_SECONDS + 2.5, (
        f"With no request running, the process should exit soon after the drain; it took "
        f"{took:.1f} s"
    )


async def test_in_flight_request_finishes_and_new_connections_stop_after_the_drain(
    start_server,
) -> None:
    server = await start_server()
    request = asyncio.create_task(get(f"{server.url}/work?seconds=2.5", timeout=15))
    await server.query_running("pg_sleep")
    sent = server.sigterm()

    await asyncio.sleep(DRAIN_SECONDS + 0.6)
    assert not request.done(), "the in-flight request ended early"
    try:
        late = await get(f"{server.url}/healthz", timeout=2)
    except httpx.HTTPError:
        late = None  # refused: the server stopped accepting, as it should after the drain
    assert late is None, (
        f"{DRAIN_SECONDS + 0.6:.1f} s after SIGTERM the app still accepted a new connection. After "
        "the drain, call Uvicorn's own SIGTERM handler so it stops accepting."
    )

    try:
        response = await request
    except httpx.HTTPError as e:
        pytest.fail(
            f"The in-flight request was dropped ({e!r}). A graceful shutdown lets it finish.\n"
            f"{server.output()}"
        )
    assert response.status_code == 200, response.text
    assert response.json() == {"slept": 2.5}

    code = await server.wait_exit(DEADLINE - (time.monotonic() - sent))
    assert_clean_exit(server, code)
    lines = assert_disposed(server)
    assert lines[-1].endswith("checked_out=0"), (
        f"The engine was disposed while a connection was still checked out: {lines[-1]}"
    )


async def test_a_stuck_request_is_cut_at_the_deadline(start_server) -> None:
    server = await start_server()
    request = asyncio.create_task(get(f"{server.url}/work?seconds=30", timeout=40))
    await server.query_running("pg_sleep")
    sent = server.sigterm()

    code = await server.wait_exit(DEADLINE)
    took = time.monotonic() - sent
    assert_clean_exit(server, code)
    assert took >= DRAIN_SECONDS + SHUTDOWN_TIMEOUT - 0.5, (
        f"The process exited {took:.1f} s after SIGTERM: it gave the request less than the "
        f"{SHUTDOWN_TIMEOUT} s graceful timeout"
    )
    assert_disposed(server)  # the lifespan shutdown still runs after the cancel
    request.cancel()
    await asyncio.gather(request, return_exceptions=True)


async def test_the_graceful_timeout_comes_from_the_settings(start_server) -> None:
    server = await start_server(SHUTDOWN_TIMEOUT="1")
    request = asyncio.create_task(get(f"{server.url}/work?seconds=30", timeout=40))
    await server.query_running("pg_sleep")
    sent = server.sigterm()

    limit = DRAIN_SECONDS + 1 + 1.2
    code = await server.wait_exit(limit + 4)
    took = time.monotonic() - sent
    assert_clean_exit(server, code)
    assert took <= limit, (
        f"With SHUTDOWN_TIMEOUT=1 the process exited {took:.1f} s after SIGTERM (expected about "
        f"{DRAIN_SECONDS + 1:g} s). Pass timeout_graceful_shutdown=settings.shutdown_timeout, "
        "not a fixed number."
    )
    request.cancel()
    await asyncio.gather(request, return_exceptions=True)


async def test_engine_disposed_once_after_an_idle_shutdown(start_server) -> None:
    server = await start_server()
    assert (await get(f"{server.url}/readyz")).status_code == 200  # opens a pooled connection
    server.sigterm()
    code = await server.wait_exit(DEADLINE)
    assert_clean_exit(server, code)
    lines = assert_disposed(server)
    assert len(lines) == 1, f"dispose() ran {len(lines)} times: {lines}"
    assert lines[0].endswith("checked_out=0"), lines[0]


async def test_a_second_sigterm_skips_the_rest_of_the_drain(start_server) -> None:
    server = await start_server(DRAIN_SECONDS="8")
    sent = server.sigterm()
    await asyncio.sleep(1.6)
    assert server.proc.poll() is None, (
        "DRAIN_SECONDS is 8, but the process exited within 1.6 s of SIGTERM: use "
        "settings.drain_seconds, not a fixed number"
    )
    try:
        ready = await get(f"{server.url}/readyz", timeout=2)
    except httpx.HTTPError:
        pytest.fail(
            "1.6 s into an 8 s drain the app refused new connections: the drain is too short"
        )
    assert ready.status_code == 503
    server.sigterm()
    code = await server.wait_exit(3)
    took = time.monotonic() - sent
    assert code is not None, (
        "A second SIGTERM during the drain should start Uvicorn's shutdown at once "
        f"(still running {took:.1f} s after the first signal, drain 8 s)"
    )
    assert_clean_exit(server, code)
    assert_disposed(server)
