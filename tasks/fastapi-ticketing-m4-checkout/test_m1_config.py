"""Milestone 1: the configuration is checked at startup, and `python -m app` serves the app."""

import json
import signal
import subprocess
import time

import httpx
import pytest
from conftest import JWT_SECRET, PYTHON, TASK_DIR, free_port, subprocess_env
from sqlalchemy.engine import make_url

SHORT_SECRET = "short-secret-Zq81"


def run_app(env: dict[str, str], cwd: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            [PYTHON, "-m", "app"],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired as e:
        pytest.fail(
            "`python -m app` with a bad configuration was still running after 30 s: check the "
            f"settings before starting the server, and exit. Output: {e.stdout!r} {e.stderr!r}",
            pytrace=False,
        )


def good_env(db_url: str, port: int) -> dict[str, str]:
    return subprocess_env(
        DATABASE_URL=db_url, JWT_SECRET=JWT_SECRET, HOST="127.0.0.1", PORT=str(port)
    )


BAD_SETTINGS = [
    ("JWT_SECRET", SHORT_SECRET),
    ("DATABASE_URL", None),
    ("DATABASE_URL", "sqlite:///ticketly.db"),
    ("JWT_SECRET", None),
    ("PORT", "eighty"),
    ("PORT", "70000"),
    ("LOG_LEVEL", "LOUD"),
    ("READY_TIMEOUT_SECONDS", "0"),
]
# Every case starts a Python process: the whole matrix runs in milestone 1, one case later on.
if not TASK_DIR.name.endswith("m1-foundation"):
    BAD_SETTINGS = BAD_SETTINGS[:1]


@pytest.mark.time_limit(60)
@pytest.mark.parametrize(("name", "value"), BAD_SETTINGS)
def test_a_bad_setting_stops_the_app_with_a_clear_message(
    db_url: str, tmp_path, name: str, value: str | None
) -> None:
    env = good_env(db_url, free_port())
    if value is None:
        del env[name]
    else:
        env[name] = value
    result = run_app(env, str(tmp_path))
    output = result.stdout + result.stderr
    assert result.returncode != 0, (
        f"{name}={value!r}: `python -m app` must exit with a non-zero status, got "
        f"{result.returncode}. Output: {output!r}"
    )
    assert name.lower() in output.lower(), (
        f"{name}={value!r}: the message must name the bad setting ({name}). Output: {output!r}"
    )
    assert "Traceback" not in output, (
        f"{name}={value!r}: print a clear message, not a traceback. Output: {output}"
    )
    assert SHORT_SECRET not in output and JWT_SECRET not in output, (
        "the message must not print a secret's value (pydantic's ValidationError text includes "
        f"input_value=...). Output: {output!r}"
    )


@pytest.mark.time_limit(90)
def test_a_good_configuration_serves_logs_json_and_stops_on_sigterm(db_url: str, tmp_path) -> None:
    port = free_port()
    proc = subprocess.Popen(
        [PYTHON, "-m", "app"],
        cwd=str(tmp_path),
        env=good_env(db_url, port),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 45
        healthz = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                healthz = httpx.get(f"{base}/healthz", timeout=1)
                break
            except httpx.TransportError:
                time.sleep(0.1)
        assert healthz is not None, (
            f"`python -m app` didn't answer on HOST:PORT ({base}) within 45 s "
            f"(exit status {proc.poll()})"
        )
        assert healthz.status_code == 200, healthz.text
        ready = httpx.get(f"{base}/readyz?probe=secret-q", timeout=5)
        assert ready.status_code == 200, ready.text
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pytest.fail("the app didn't stop within 10 s of SIGTERM", pytrace=False)
        output = proc.stdout.read() if proc.stdout else ""
        # Uvicorn shuts down, then exits with the signal it caught (status -15, or 143 in a shell).
        assert proc.returncode in (0, -signal.SIGTERM), (
            f"after SIGTERM the app must shut down, got exit status {proc.returncode}. "
            f"Output: {output}"
        )
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    records = []
    for line in output.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    paths = [(r.get("path"), r.get("status")) for r in records]
    assert ("/healthz", 200) in paths and ("/readyz", 200) in paths, (
        "the real server must log each request as one JSON line on stdout or stderr, with "
        f"`path` and `status` keys. JSON lines seen: {records!r}. Output: {output!r}"
    )
    assert "secret-q" not in output, "never log the query string: it can carry tokens and codes"
    password = make_url(db_url).password
    assert JWT_SECRET not in output and db_url not in output, (
        "never log a secret setting at startup (JWT_SECRET, or DATABASE_URL with its password)"
    )
    if password:
        assert f":{password}@" not in output, "never log the database password"


def test_the_task_folder_has_the_project_layout() -> None:
    for path in ["app/main.py", "app/__main__.py", "alembic.ini", "migrations/env.py"]:
        assert (TASK_DIR / path).is_file(), f"missing {path}"
