"""The grader of fastapi-test-db-fixtures. You don't need to change this file.

It runs the grader's probe tests (grader/probe_*.py) with your tests/conftest.py, in a temporary
copy of this task, in a pytest process of their own. Each probe uses your fixtures (`db_url`,
`db_session`, `app`, `client`) and checks one promise of the README: a separate database built by
the migrations, the app on the test's transaction, and no data left between tests.
"""

import asyncio
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import pytest
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

TASK_DIR = Path(__file__).resolve().parent
TASK_ID = TASK_DIR.name
GRADER = TASK_DIR / "grader"
DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
RUN_TIMEOUT = 120
SCHEMA_TABLES = {"users", "events", "bookings"}
PYTEST_INI = """[pytest]
asyncio_mode = auto
asyncio_default_fixture_loop_scope = function
"""
PROBE_FILES = sorted(GRADER.glob("probe_[0-9]*.py"))
PROBES = [
    (f"test_{f.stem}", name)
    for f in PROBE_FILES
    for name in re.findall(r"^async def (test_\w+)", f.read_text(encoding="utf-8"), re.M)
]

# sha256 of every file the grader copies from app/ and migrations/ (line endings normalized).
APP_FILES = {
    "app/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "app/core/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "app/core/config.py": "71d8c038a36829c37bb4123000f252447edc9dafc8be224f016fddbe28b2b2c2",
    "app/core/db.py": "7c3f1db2f92af2b70863e16e89e9c898480b651d7a1c4dd5430ff14631591185",
    "app/core/errors.py": "2277a23b56b4e27e08393e58b2d6e0ff2edf1286dd2421d2416640e1cadb43d9",
    "app/core/security.py": "67f4c1535adebb4d67270dd302698ccc17e9eec81063c0a696381a1c8af36f5a",
    "app/deps.py": "cd6a41634ca3445cb8943dd431b7c42c3ebb2bed57a5f82196a7dcaeeaad979d",
    "app/main.py": "0c10cca859a58e937238326b31c972fe39df71a551232f863ccc7168522a1361",
    "app/models.py": "6325713c3cf7ddc9bf2e4970a0bd1b52b1a32898bc326606d31c9b06485ac1be",
    "app/routers/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "app/routers/auth.py": "d6a83e1107b1be27f231e22ccf471ae206b08b8d2147e8f8cc60393cac1782e8",
    "app/routers/bookings.py": "b346c68db09caa4d1fc00c16bfcccffc5c918325c4096d0188fdda6d513ac28a",
    "app/routers/events.py": "d8d0f6481294e1c5c6a85efc0620dfd2f1a4b79a62e256ce9c2300762d673bc4",
    "app/schemas.py": "fbd648b4df384f7c38e81a729bff5b2725a62f0bcb57b731827faa4abf7d1267",
    "migrations/env.py": "81d1469af35db4cb316d090cdfa5ddfef3077a9908b0b408ce3b12e0497fedea",
    "migrations/script.py.mako": "e116bd1ede171249a074799e7926d327e321e3aa5c0bf41590025d97a4b6ae09",
    "migrations/versions/0001_initial.py": (
        "f2b2554ea74ca4c647a196b72f9f415c026b606be0bdaf76d5306a41468dc5f4"
    ),
    "alembic.ini": "ca69230a947b5ca2aa7f8fc43c4f5d8fe6c9d459534f33d14cc6b100e8c3a90b",
}


class _TestEnv(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = DEFAULT_URL


@dataclass
class Outcome:
    passed: bool
    message: str


@dataclass
class ProbeRun:
    returncode: int
    output: str
    outcomes: dict[tuple[str, str], Outcome]
    recorded: dict[str, str]
    sql: dict | None


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _app_files() -> dict[str, str]:
    out = {}
    for top in ("app", "migrations"):
        for p in sorted((TASK_DIR / top).rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix in {".py", ".mako"}:
                out[p.relative_to(TASK_DIR).as_posix()] = _digest(p)
    out["alembic.ini"] = _digest(TASK_DIR / "alembic.ini")
    return out


def _skip_tests_and_caches(directory: str, names: list[str]) -> set[str]:
    """Your own test files stay behind: only your conftest.py and helper modules are copied."""
    caches = {"__pycache__", ".pytest_cache", ".pytest-tmp"}
    return {n for n in names if n in caches or (n.startswith("test_") and n.endswith(".py"))}


def _prepare(root: Path) -> None:
    ignore = shutil.ignore_patterns("__pycache__")
    shutil.copytree(TASK_DIR / "app", root / "app", ignore=ignore)
    shutil.copytree(TASK_DIR / "migrations", root / "migrations", ignore=ignore)
    shutil.copy(TASK_DIR / "alembic.ini", root / "alembic.ini")
    shutil.copytree(TASK_DIR / "tests", root / "tests", ignore=_skip_tests_and_caches)
    (root / "tests" / "__init__.py").touch()
    shutil.copy(GRADER / "probe_helpers.py", root / "tests" / "probe_helpers.py")
    for f in PROBE_FILES:
        shutil.copy(f, root / "tests" / f"test_{f.stem}.py")
    shutil.copy(GRADER / "devtrail_probe.py", root / "devtrail_probe.py")
    (root / "pytest.ini").write_text(PYTEST_INI, encoding="utf-8")


def _outcomes(report: Path) -> dict[tuple[str, str], Outcome]:
    out: dict[tuple[str, str], Outcome] = {}
    if not report.exists():
        return out
    for case in ET.parse(report).getroot().iter("testcase"):
        module = case.get("classname", "").rsplit(".", 1)[-1]
        problem = next((c for c in case if c.tag in {"failure", "error"}), None)
        skipped = next((c for c in case if c.tag == "skipped"), None)
        if problem is not None:
            text = (problem.get("message") or "") + "\n" + (problem.text or "")
            out[(module, case.get("name", ""))] = Outcome(False, text.strip()[-2500:])
        elif skipped is not None:
            out[(module, case.get("name", ""))] = Outcome(False, "skipped")
        else:
            out[(module, case.get("name", ""))] = Outcome(True, "")
    return out


def _stop(proc: subprocess.Popen) -> None:
    """Asks pytest to stop (Ctrl-C, so fixtures can drop their database), then kills it."""
    try:
        if os.name == "posix":
            proc.send_signal(signal.SIGINT)
        else:
            proc.terminate()
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


async def _server():
    server = make_url(_TestEnv().database_url)
    dsn = server.set(drivername="postgresql").render_as_string(hide_password=False)
    return await asyncpg.connect(dsn, timeout=5)


async def _drop(names: set[str]) -> None:
    if not names:
        return
    conn = await _server()
    try:
        for name in sorted(names):
            await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await conn.close()


@pytest.fixture(scope="module")
def probe_run(tmp_path_factory: pytest.TempPathFactory) -> ProbeRun:
    if not (TASK_DIR / "tests" / "conftest.py").exists():
        pytest.fail("Write your fixtures in tests/conftest.py.", pytrace=False)
    root = tmp_path_factory.mktemp("probes")
    _prepare(root)
    recorded_file = root / "recorded.txt"
    sql_file = root / "sql.json"
    env = {
        **os.environ,
        "DATABASE_URL": _TestEnv().database_url,
        "DEVTRAIL_PROBE_OUT": str(recorded_file),
        "DEVTRAIL_SQL_OUT": str(sql_file),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    args = [
        sys.executable,
        "-m",
        "pytest",
        "tests",
        "-p",
        "devtrail_probe",
        "-p",
        "no:cacheprovider",
    ]
    args += ["-q", "--color=no", "--junitxml", str(root / "report.xml")]
    args += ["--basetemp", str(root / ".pytest-tmp")]
    log = root / "output.txt"
    with open(log, "w", encoding="utf-8") as out:
        proc = subprocess.Popen(args, cwd=root, env=env, stdout=out, stderr=subprocess.STDOUT)
        try:
            code = proc.wait(timeout=RUN_TIMEOUT)
        except subprocess.TimeoutExpired:
            _stop(proc)
            code = -1
    output = log.read_text(encoding="utf-8", errors="replace")
    if code == -1:
        output = f"Timed out after {RUN_TIMEOUT} s.\n{output}"
        # A stopped run can't drop its test database: drop the ones this run used, only those.
        db_log = root / ".devtrail-dbs"
        used = set(db_log.read_text(encoding="utf-8").split()) if db_log.exists() else set()
        server_db = make_url(_TestEnv().database_url).database
        asyncio.run(_drop({d for d in used if d.startswith("devtrail_test_") and d != server_db}))
    sql = json.loads(sql_file.read_text(encoding="utf-8")) if sql_file.exists() else None
    recorded = {}
    if recorded_file.exists():
        for line in recorded_file.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            recorded[key] = value
    return ProbeRun(code, output, _outcomes(root / "report.xml"), recorded, sql)


def test_the_app_is_unchanged() -> None:
    """The probes test your fixtures against the app as given: keep it as it is."""
    current = _app_files()
    changed = sorted(f for f in set(APP_FILES) | set(current) if APP_FILES.get(f) != current.get(f))
    assert not changed, (
        f"These files differ from the task's app: {changed}. Restore them with `git checkout main "
        f"-- tasks/{TASK_ID}/app tasks/{TASK_ID}/migrations tasks/{TASK_ID}/alembic.ini`."
    )


@pytest.mark.parametrize(("module", "probe"), PROBES, ids=[p for _, p in PROBES])
def test_probe(probe_run: ProbeRun, module: str, probe: str) -> None:
    outcome = probe_run.outcomes.get((module, probe))
    if outcome is None:
        tail = "\n".join(probe_run.output.strip().splitlines()[-30:])
        pytest.fail(f"The probe {probe} didn't run. pytest said:\n{tail}", pytrace=False)
    if not outcome.passed:
        pytest.fail(f"Probe {probe} failed with your fixtures:\n{outcome.message}", pytrace=False)


async def _database_exists(name: str) -> bool:
    server = make_url(_TestEnv().database_url)
    dsn = server.set(drivername="postgresql").render_as_string(hide_password=False)
    conn = await asyncpg.connect(dsn, timeout=5)
    try:
        return bool(await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name))
    finally:
        await conn.close()


def test_the_test_database_is_dropped_at_the_end(probe_run: ProbeRun) -> None:
    name = probe_run.recorded.get("database")
    assert name, "The probes never saw your test database (see the failing probes)."
    assert not asyncio.run(_database_exists(name)), (
        f"The test database {name!r} still exists after the run: drop it in db_url's teardown "
        "(`DROP DATABASE ... WITH (FORCE)`, in a `finally:`)."
    )


def test_the_schema_came_from_the_migrations(probe_run: ProbeRun) -> None:
    """The tables the app wrote to were created by migrations/versions/, in that database."""
    assert probe_run.sql is not None, "The probe plugin wrote nothing (see the failing probes)."
    app_dbs = [n for n, db in probe_run.sql["databases"].items() if db["insert_events"]]
    assert app_dbs, (
        "No event was ever inserted into a PostgreSQL database (see the failing probes)."
    )
    for name in app_dbs:
        db = probe_run.sql["databases"][name]
        missing = sorted(SCHEMA_TABLES - set(db["migration_tables"]))
        assert not missing and db["alembic_version"], (
            f"The tables {missing or sorted(SCHEMA_TABLES)} of {name!r} were not created by the "
            "migrations in migrations/versions/. Run `command.upgrade(cfg, 'head')` on the empty "
            "test database (in the test process, or in a Python subprocess that inherits the "
            "environment, so the grader sees its SQL); Base.metadata.create_all() (with or "
            "without `alembic stamp`) doesn't test the migrations production runs."
        )
