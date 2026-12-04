"""The grader of fastapi-testing-project. You don't need to change this file.

It grades the tests you write in tests/ by mutation:
1. Your tests run against the app as it is in app/. Every test must pass, on a PostgreSQL test
   database of their own (not the one in DATABASE_URL) whose schema the Alembic migrations built.
2. Only then, your tests run again against copies of the app with one bug planted in each (the
   MUTANTS below). For every copy, at least one of your tests must fail. A planted bug that no test
   notices "survived", and the grader names it.

Each run happens in a temporary copy (app/, migrations/, alembic.ini and your tests/) in its own
pytest process, with DATABASE_URL set the way your own runs see it. The runs happen one at a time,
so a failure can only come from the copy being tested. The whole grading stops at the first run
that times out.
"""

import asyncio
import hashlib
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import pytest
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

TASK_DIR = Path(__file__).resolve().parent
TASK_ID = TASK_DIR.name
DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
RUN_TIMEOUT = 60  # seconds per run of your tests; the reference tests take about 2
TOTAL_TIMEOUT = 150  # seconds for all the runs together
RACE_TRIES = 3  # a race is probabilistic: each race mutant gets up to three runs to be caught
SCHEMA_TABLES = {"users", "events", "bookings"}
PYTEST_INI = """[pytest]
asyncio_mode = auto
asyncio_default_fixture_loop_scope = function
"""


@dataclass(frozen=True)
class Mutant:
    id: str
    hint: str  # what the bug does, shown when it survives
    file: str
    edits: tuple[tuple[str, str], ...]  # (exact text in the file, replacement)
    race: bool = False


LOCK_THEN_COUNT = """\
        event = await session.scalar(select(Event).where(Event.id == event_id).with_for_update())
        if event is None:
            raise NotFoundError(f"Event {event_id} not found")
        sold = await session.scalar(
            select(func.coalesce(func.sum(Booking.quantity), 0)).where(Booking.event_id == event_id)
        )
"""
COUNT_THEN_LOCK = """\
        sold = await session.scalar(
            select(func.coalesce(func.sum(Booking.quantity), 0)).where(Booking.event_id == event_id)
        )
        event = await session.scalar(select(Event).where(Event.id == event_id).with_for_update())
        if event is None:
            raise NotFoundError(f"Event {event_id} not found")
"""

MUTANTS = (
    Mutant(
        "oversell-race",
        "Bookings no longer lock the event row (no FOR UPDATE), so concurrent bookings can sell "
        "more seats than the event has. Many booking requests at once, each on its own connection "
        "with committed data, show it.",
        "app/routers/bookings.py",
        ((".where(Event.id == event_id).with_for_update())", ".where(Event.id == event_id))"),),
        race=True,
    ),
    Mutant(
        "count-before-lock",
        "Bookings still lock the event row (the SQL has FOR UPDATE), but count the seats sold "
        "before taking the lock, so two concurrent bookings can both see the last seats as free. "
        "Only many booking requests at once on committed data show it.",
        "app/routers/bookings.py",
        ((LOCK_THEN_COUNT, COUNT_THEN_LOCK),),
        race=True,
    ),
    Mutant(
        "bola",
        "GET /bookings/{id} forgot the ownership check: any buyer can read anyone's booking.",
        "app/routers/bookings.py",
        (
            (
                "Booking.id == booking_id, Booking.user_id == principal.user.id",
                "Booking.id == booking_id",
            ),
        ),
    ),
    Mutant(
        "pagination-off-by-one",
        "GET /events returns one event more than `limit` on every page.",
        "app/routers/events.py",
        ((".offset(offset).limit(limit))", ".offset(offset).limit(limit + 1))"),),
    ),
    Mutant(
        "wrong-status",
        "Booking more tickets than are left answers 400 instead of 409 (the error code is "
        "still sold_out).",
        "app/routers/bookings.py",
        (
            (
                "from app.core.errors import ConflictError, NotFoundError",
                "from app.core.errors import AppError, NotFoundError",
            ),
            ('raise ConflictError("sold_out"', 'raise AppError("sold_out"'),
        ),
    ),
    Mutant(
        "missing-scope",
        "POST /events no longer asks for the events:write scope: any logged-in user can create "
        "events.",
        "app/routers/events.py",
        (('Security(get_current_user, scopes=["events:write"])', "Security(get_current_user)"),),
    ),
    Mutant(
        "expired-token",
        "Access tokens are accepted after they expire.",
        "app/core/security.py",
        (
            (
                'options={"require": ["exp", "iat", "sub", "iss", "aud"]},',
                'options={"require": ["exp", "iat", "sub", "iss", "aud"], "verify_exp": False},',
            ),
        ),
    ),
    Mutant(
        "validation-gap",
        "A booking's quantity has no upper limit any more (the schema says 1 to 10).",
        "app/schemas.py",
        (("quantity: int = Field(ge=1, le=10)", "quantity: int = Field(ge=1)"),),
    ),
    Mutant(
        "seats-left",
        "seats_left in the event responses ignores the bookings.",
        "app/routers/events.py",
        (("seats_left=event.capacity - sold,", "seats_left=event.capacity,"),),
    ),
)

# sha256 of every file the grader copies from app/ and migrations/ (line endings normalized). Your
# tests are graded against this app: change it and the planted bugs no longer mean anything.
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
    "alembic.ini": "f1c05d7d76ce6924ccd5e40a352c41c3aee9fafd5cadb9d6e907f09548a2a1e3",
}


class _TestEnv(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = DEFAULT_URL


@dataclass
class Run:
    variant: str
    returncode: int
    output: str
    probe: dict | None
    timed_out: bool = False

    @property
    def tail(self) -> str:
        lines = self.output.strip().splitlines()
        return "\n".join(lines[-40:])

    databases: frozenset[str] = frozenset()  # every database the run's SQL went to

    @property
    def source_reads(self) -> list[str]:
        return (self.probe or {}).get("source_reads", [])

    @property
    def call_failures(self) -> list[str]:
        """Tests that failed in their body: what counts as catching a bug."""
        return (self.probe or {}).get("call_failures", [])

    @property
    def fixture_errors(self) -> list[str]:
        return (self.probe or {}).get("fixture_errors", [])

    @property
    def test_databases(self) -> frozenset[str]:
        server_db = make_url(_TestEnv().database_url).database
        return frozenset(d for d in self.databases if d != server_db)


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


def _ignore(directory: str, names: list[str]) -> set[str]:
    return {n for n in names if n in {"__pycache__", ".pytest_cache", ".pytest-tmp"}}


def _prepare(root: Path, mutant: Mutant | None) -> Path:
    shutil.copytree(TASK_DIR / "app", root / "app", ignore=_ignore)
    shutil.copytree(TASK_DIR / "migrations", root / "migrations", ignore=_ignore)
    shutil.copytree(TASK_DIR / "tests", root / "tests", ignore=_ignore)
    shutil.copy(TASK_DIR / "alembic.ini", root / "alembic.ini")
    shutil.copy(TASK_DIR / "grader" / "devtrail_probe.py", root / "devtrail_probe.py")
    (root / "pytest.ini").write_text(PYTEST_INI, encoding="utf-8")
    if mutant is not None:
        target = root / mutant.file
        source = target.read_text(encoding="utf-8").replace("\r\n", "\n")
        for old, new in mutant.edits:
            assert source.count(old) == 1, f"{mutant.file} no longer contains {old!r}"
            source = source.replace(old, new)
        target.write_text(source, encoding="utf-8")
    return root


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


def _run(root: Path, variant: str, timeout: float) -> Run:
    probe_out = root / "probe.json"
    env = {
        **os.environ,
        "DATABASE_URL": _TestEnv().database_url,
        "DEVTRAIL_SQL_OUT": str(probe_out),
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
    args += ["-q", "--color=no", "--basetemp", str(root / ".pytest-tmp")]
    log = root / "output.txt"
    timed_out = False
    with open(log, "w", encoding="utf-8") as out:
        proc = subprocess.Popen(args, cwd=root, env=env, stdout=out, stderr=subprocess.STDOUT)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _stop(proc)
            code = -1
    output = log.read_text(encoding="utf-8", errors="replace")
    if timed_out:
        output = f"Timed out after {timeout:.0f} s.\n{output}"
    probe = json.loads(probe_out.read_text(encoding="utf-8")) if probe_out.exists() else None
    db_log = root / ".devtrail-dbs"  # written by the plugin as soon as a database is used
    names = db_log.read_text(encoding="utf-8").split() if db_log.exists() else []
    run = Run(variant, code, output, probe, timed_out, frozenset(names))
    if timed_out:
        # A stopped run can't drop its test database: drop the ones this run used, and only those.
        _drop_databases({d for d in run.test_databases if d.startswith("devtrail_test_")})
    return run


def _dsn(database: str | None = None) -> str:
    url = make_url(_TestEnv().database_url).set(drivername="postgresql")
    if database is not None:
        url = url.set(database=database)
    return url.render_as_string(hide_password=False)


async def _query(sql: str, database: str | None = None) -> list:
    conn = await asyncpg.connect(_dsn(database), timeout=5)
    try:
        return await conn.fetch(sql)
    finally:
        await conn.close()


def _drop_databases(names: set[str]) -> None:
    for name in sorted(names):
        try:
            asyncio.run(_query(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        except (OSError, asyncpg.PostgresError, TimeoutError):
            pass


def _dev_snapshot() -> dict[str, int] | None:
    """The tables of the DATABASE_URL database and their row counts."""

    async def snap() -> dict[str, int]:
        conn = await asyncpg.connect(_dsn(), timeout=5)
        try:
            tables = await conn.fetch(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
            )
            return {
                t["tablename"]: await conn.fetchval(f'SELECT count(*) FROM "{t["tablename"]}"')
                for t in tables
            }
        finally:
            await conn.close()

    try:
        return asyncio.run(snap())
    except (OSError, asyncpg.PostgresError, TimeoutError):
        return None


@dataclass
class Results:
    runs: dict[str, Run]
    stopped: str | None  # why the remaining runs were skipped
    dev_before: dict[str, int] | None
    dev_after: dict[str, int] | None


@pytest.fixture(scope="module")
def results(tmp_path_factory: pytest.TempPathFactory) -> Results:
    tests_dir = TASK_DIR / "tests"
    if not any(tests_dir.rglob("test_*.py")):
        pytest.fail("Write your tests in tests/test_*.py first.", pytrace=False)
    deadline = time.monotonic() + TOTAL_TIMEOUT
    # Neutral, shuffled folder names: a run can't tell which copy has which bug.
    names = iter(random.sample(range(100, 1000), len(MUTANTS) + RACE_TRIES * 2 + 1))
    runs: dict[str, Run] = {}
    stopped: str | None = None

    def run(variant: str, mutant: Mutant | None) -> bool:
        """One run, alone. False when the grading must stop (a timeout, or no time left)."""
        nonlocal stopped
        left = deadline - time.monotonic()
        if left < 5:
            stopped = f"the grading ran out of time ({TOTAL_TIMEOUT} s for all runs)"
            return False
        root = _prepare(tmp_path_factory.mktemp(f"run{next(names)}", numbered=False), mutant)
        runs[variant] = _run(root, variant, min(RUN_TIMEOUT, left))
        if runs[variant].timed_out:
            stopped = f"a run of your tests timed out (on the copy for {variant!r})"
            return False
        return True

    dev_before = _dev_snapshot()
    ok = run("correct", None)
    dev_after = _dev_snapshot()
    if ok and runs["correct"].returncode == 0:
        for mutant in MUTANTS:
            for _ in range(RACE_TRIES if mutant.race else 1):
                if not run(mutant.id, mutant) or runs[mutant.id].call_failures:
                    break
            if stopped:
                break
    return Results(runs, stopped, dev_before, dev_after)


def test_the_app_is_unchanged() -> None:
    """Your tests are graded against the app in app/ as given: keep it as it is."""
    changed = sorted(f for f, h in _app_files().items() if APP_FILES.get(f) != h)
    missing = sorted(set(APP_FILES) - set(_app_files()))
    assert not changed and not missing, (
        f"These files differ from the task's app: {changed + missing}. Write tests, not app code: "
        f"restore them with `git checkout main -- tasks/{TASK_ID}/app tasks/{TASK_ID}/migrations "
        f"tasks/{TASK_ID}/alembic.ini`."
    )


def test_your_tests_pass_against_the_correct_app(results: Results) -> None:
    if "correct" not in results.runs:
        pytest.fail(f"Your tests didn't run: {results.stopped}.", pytrace=False)
    run = results.runs["correct"]
    assert run.returncode == 0, (
        "Your tests must all pass against the app as given (exit code "
        f"{run.returncode}). pytest said:\n{run.tail}"
    )
    assert run.probe and run.probe["collected"] >= 1, "No tests ran."


def test_your_tests_run_on_their_own_postgresql_database(results: Results) -> None:
    if "correct" not in results.runs:
        pytest.fail(f"Your tests didn't run: {results.stopped}.", pytrace=False)
    run = results.runs["correct"]
    probe = run.probe
    assert probe is not None, f"The probe plugin wrote nothing:\n{run.tail}"
    other = sorted(d for d in probe["dialects"] if d != "postgresql")
    assert not other, (
        f"Some SQL went to {other}, not PostgreSQL. Test on the database production uses: SQLite "
        "has no FOR UPDATE and other rules for types, constraints and locks."
    )
    databases = probe["databases"]
    app_dbs = [name for name, db in databases.items() if db["lock_event"] and db["insert_bookings"]]
    assert app_dbs, (
        "The app's own queries must run on the test database: book tickets through the API, with "
        "no fake session or repository in their place (the booking's INSERT and the event's "
        "SELECT ... FOR UPDATE never reached PostgreSQL)."
    )
    server_db = make_url(_TestEnv().database_url).database
    assert server_db not in app_dbs, (
        f"Your tests ran on {server_db!r}, the database in DATABASE_URL. Create a database of your "
        "own for the run (devtrail_test_<random>), migrate it, and drop it at the end."
    )
    writes = databases.get(server_db, {}).get("writes", 0)
    changed = results.dev_before is not None and results.dev_before != results.dev_after
    assert not writes and not changed, (
        f"Your tests changed {server_db!r}, the database in DATABASE_URL (tables or rows). Only "
        "the test database may be written to."
    )
    for name in app_dbs:
        db = databases[name]
        missing = sorted(SCHEMA_TABLES - set(db["migration_tables"]))
        assert not missing and db["alembic_version"], (
            f"The tables {missing or sorted(SCHEMA_TABLES)} of the test database {name!r} were not "
            "created by the migrations in migrations/versions/. Run `command.upgrade(cfg, 'head')` "
            "on the empty test database (in the test process, or in a Python subprocess that "
            "inherits the environment, so the grader sees its SQL); Base.metadata.create_all() "
            "(with or without `alembic stamp`) doesn't test the migrations production runs."
        )


def test_your_tests_check_behaviour_not_source(results: Results) -> None:
    if "correct" not in results.runs:
        pytest.fail(f"Your tests didn't run: {results.stopped}.", pytrace=False)
    reads = results.runs["correct"].source_reads
    assert not reads, (
        f"Your tests read the app's source files ({reads}). Test what the app does through the API "
        "and the database, not what its code looks like."
    )


@pytest.mark.parametrize("mutant", MUTANTS, ids=[m.id for m in MUTANTS])
def test_your_tests_catch_the_planted_bug(results: Results, mutant: Mutant) -> None:
    correct = results.runs.get("correct")
    if correct is None or correct.returncode != 0:
        pytest.fail("First make your tests pass against the correct app.", pytrace=False)
    run = results.runs.get(mutant.id)
    if run is None or run.timed_out:
        pytest.fail(
            f"Not graded: {results.stopped}. Make every test finish quickly (the reference suite "
            f"takes about 2 s per run; each run may take {RUN_TIMEOUT} s, all of them "
            f"{TOTAL_TIMEOUT} s).",
            pytrace=False,
        )
    if run.source_reads:
        pytest.fail(
            f"Planted bug not caught: {mutant.hint} Your tests read the app's source files "
            f"({run.source_reads}), and a test that inspects code doesn't count.",
            pytrace=False,
        )
    if run.call_failures:
        return  # caught: a test failed in its body
    if run.returncode == 0:
        pytest.fail(
            f"Planted bug survived: {mutant.hint} Every one of your tests still passed. Write a "
            "test that fails when the app behaves like this.",
            pytrace=False,
        )
    pytest.fail(
        f"Planted bug not caught: {mutant.hint} No test failed in its body; only fixtures failed "
        f"or pytest stopped (exit code {run.returncode}), which doesn't count as catching it. "
        f"Fixture errors: {run.fixture_errors or 'none'}.\n{run.tail}",
        pytrace=False,
    )
