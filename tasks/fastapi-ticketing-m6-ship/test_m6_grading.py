"""Milestone 6: your own test suite, graded by mutation. You don't need to change this file.

It grades the tests you write in tests/:
1. Your tests run against Ticketly as it is in grader/ticketly/ (a frozen copy of the reference
   app: the same contract as yours). Every test must pass, on a PostgreSQL test database of their
   own (not the one in DATABASE_URL) whose schema the Alembic migrations built.
2. Only then, your tests run again against copies of that app with one bug planted in each (the
   MUTANTS below). For every copy, at least one of your tests must fail in its body. A planted bug
   that no test notices "survived", and the grader names it.

Each run happens in a temporary copy (app/, migrations/, alembic.ini and your tests/) in its own
pytest process, with DATABASE_URL set the way your own runs see it. The runs happen one at a time,
strictly, so a failure can only come from the copy being tested. The whole grading stops at the
first run that times out. A test that fails in a fixture doesn't count as catching a bug.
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
GRADED = TASK_DIR / "grader" / "ticketly"
TASK_ID = TASK_DIR.name
DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
RUN_TIMEOUT = 60  # seconds per run of your tests; the reference tests take about 4
TOTAL_TIMEOUT = 150  # seconds for all the runs together
RACE_TRIES = 3  # a race is probabilistic: each race mutant gets up to three runs to be caught
SCHEMA_TABLES = {"users", "events", "seats", "holds", "orders"}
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
    extra: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()  # edits in other files


SEAT_LOCK = """\
                    select(Seat.id)
                    .where(Seat.id.in_(seat_ids), Seat.event_id == event_id)
                    .order_by(Seat.id)
                    .with_for_update()
"""
NO_SEAT_LOCK = SEAT_LOCK.replace("                    .with_for_update()\n", "")
# The race mutants also swap UNIQUE (seat_id) on hold_seats for a trigger that refuses a second
# row for a seat (inserted, or moved there by an UPDATE of seat_id) whose existing row was written
# by this same transaction, or committed before this transaction began. One request (or one
# transaction) at a time, that is always the case: holding a held seat again, or inserting a second
# row by hand (or moving a row onto a held seat), even twice in one transaction, still fails with
# a unique violation. But a trigger only sees committed rows, and another
# transaction's row written while this one was already running doesn't count, so concurrent holds
# get through (also when FOR UPDATE makes the second one wait). Only concurrent transactions can
# tell the mutants from the correct app.
HOLD_TRIGGER_SQL = """\
    op.execute(
        "ALTER TABLE hold_seats ADD COLUMN written_at timestamptz NOT NULL "
        "DEFAULT clock_timestamp()"
    )
    op.execute(
        "ALTER TABLE hold_seats ADD COLUMN written_by bigint NOT NULL DEFAULT txid_current()"
    )
    op.execute(
        "CREATE OR REPLACE FUNCTION hold_seats_one_hold() RETURNS trigger AS $$ BEGIN "
        "IF TG_OP = 'UPDATE' AND NEW.seat_id = OLD.seat_id THEN RETURN NEW; END IF; "
        "IF EXISTS (SELECT 1 FROM hold_seats s "
        "WHERE s.seat_id = NEW.seat_id "
        "AND (s.written_at < now() OR s.written_by = txid_current())) THEN "
        "RAISE unique_violation USING MESSAGE = 'seat ' || NEW.seat_id || ' is held'; "
        "END IF; RETURN NEW; END $$ LANGUAGE plpgsql"
    )
    op.execute(
        "CREATE TRIGGER hold_seats_one_hold BEFORE INSERT OR UPDATE OF seat_id ON hold_seats "
        "FOR EACH ROW EXECUTE FUNCTION hold_seats_one_hold()"
    )

"""
ORDERS_TABLE = '    op.create_table(\n        "orders",\n'
HOLD_TRIGGER = (
    "migrations/versions/0003_checkout.py",
    (
        ('        sa.UniqueConstraint("seat_id", name=op.f("uq_hold_seats_seat_id")),\n', ""),
        (ORDERS_TABLE, HOLD_TRIGGER_SQL + ORDERS_TABLE),
    ),
)
CHECK_FIRST = """\
            await on_sale_event(session, event_id)
            early = (
                await session.scalars(
                    union(
                        select(HoldSeat.seat_id)
                        .join(Hold, Hold.id == HoldSeat.hold_id)
                        .where(HoldSeat.seat_id.in_(seat_ids), Hold.expires_at > func.now()),
                        select(OrderItem.seat_id).where(OrderItem.seat_id.in_(seat_ids)),
                    )
                )
            ).all()
            if early:
                raise ConflictError("Some of these seats are held or sold", slug="seats-taken")
"""

MUTANTS = (
    Mutant(
        "oversell-race",
        "Holds no longer lock the seat rows, and the database's guard against two holds on one "
        "seat is a trigger that only sees holds committed before, so two buyers asking at the "
        "same moment can both hold it. A second hold made afterwards is still refused: only "
        "many hold requests at once, each on its own connection, show it.",
        "app/services/holds.py",
        ((SEAT_LOCK, NO_SEAT_LOCK),),
        race=True,
        extra=(HOLD_TRIGGER,),
    ),
    Mutant(
        "count-before-lock",
        "Holds still lock the seat rows (the SQL has FOR UPDATE), but check whether the seats are "
        "taken before taking the lock, so two concurrent holds can both see them free. Only many "
        "hold requests at once show it.",
        "app/services/holds.py",
        (
            ("            await on_sale_event(session, event_id)\n", CHECK_FIRST),
            ("            if taken:\n", "            if taken and False:\n"),
        ),
        race=True,
        extra=(HOLD_TRIGGER,),
    ),
    Mutant(
        "bola",
        "GET /orders/{id} forgot the ownership check: any buyer can read anyone's order.",
        "app/services/orders.py",
        (
            (
                "select(Order).where(Order.id == order_id, Order.buyer_id == buyer.id)",
                "select(Order).where(Order.id == order_id)",
            ),
        ),
    ),
    Mutant(
        "idempotency-replay",
        "A checkout retried with the same Idempotency-Key and body is no longer replayed: the "
        "retry is handled as a new request (and fails with 409 hold-used, because the hold was "
        "checked out).",
        "app/services/orders.py",
        (("        if existing is not None:\n", "        if existing is not None and False:\n"),),
    ),
    Mutant(
        "expired-hold-accepted",
        "Checkout no longer checks the hold's expiry: an expired hold is sold.",
        "app/services/orders.py",
        (
            (
                "        if not seats or hold.expires_at <= await db_clock(session):\n",
                "        if not seats:\n",
            ),
        ),
    ),
)

# sha256 of every file the grader copies from grader/ticketly (line endings normalized). Your
# tests are graded against this app: change it and the planted bugs no longer mean anything.
GRADED_FILES: dict[str, str] = {
    "app/__init__.py": ("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    "app/__main__.py": ("891c5aaf5ec488c568be62c3f257f6bd68354427441c3920c094b549ae05c808"),
    "app/core/__init__.py": ("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    "app/core/config.py": ("049763333231476eaf25e18da2b51f84483a1f0575f6340e95e7f3789a178263"),
    "app/core/cookies.py": ("01a69152eae04b162b0a1e0f39237a1360c8d6d5dc8f76632ace3519c7137cf9"),
    "app/core/cursor.py": ("c4749ee0669c92a624704f1d5e0e3d38ab8e67ca15acb58bf6bcc09f00c5680a"),
    "app/core/db.py": ("73299f2906f018aed972329a7db3793e54688e3d8a635b97475d9de764168074"),
    "app/core/errors.py": ("030d327a0d418c4708ec7e73f61aa454a07fd369159b9d7437d75b1fe7222135"),
    "app/core/lifecycle.py": ("ca7e94b5c606f552782f4b56911831be6cfd1ca67579e744ebd274856a04568b"),
    "app/core/logging.py": ("ecf925a7139bff9e015c2b5e339aae01bc062559dcccac50d2f4ad1c6ce12480"),
    "app/core/ratelimit.py": ("8dc851dc974227eded34c57445f25a89f2f3e7f74404714d8d4fb033ba0f3d1f"),
    "app/core/security.py": ("6bac0b0c74f4ae31e3acae7d0442013328628112302b5594c4e245637b0ed656"),
    "app/core/uploads.py": ("f310d0e4a99982127b8ba883e58d6ffcd083cc916503e48d3550f3e30efadd23"),
    "app/deps.py": ("0f50272d04ddf51ca586174a4dc37e651c298b690ab4a420e4a63fd26ee7dbc0"),
    "app/main.py": ("a7deff5c7e3274922f89ff14985814cb63dfed9183c267363c1dd1a1386a9aae"),
    "app/models.py": ("759e089490db1a1b0b3dce55dc65921d96061f5eeb89baf0e6aa744e3e02c861"),
    "app/routers/__init__.py": ("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    "app/routers/auth.py": ("c0dd17962d5a41023774625c589ed71db52d17a1e114f20b14ed876723c0039e"),
    "app/routers/events.py": ("d9893cba7190df8edfaa444b686b19c8d5cfdaf5adf3d0154af90d3e4ee7ae1b"),
    "app/routers/health.py": ("99f58574404784b4557729e38666720c1bb0fd9f471414d1c667ee5830a0dbea"),
    "app/routers/images.py": ("8f42de8a989b2720f38507c72e9183a81c9d9581d1cf65645d005d562857514d"),
    "app/routers/oauth.py": ("fac89bd7a36eac905d738c268992b124a4816b9417d38ded8e2a58f346315929"),
    "app/routers/orders.py": ("0c17ae896bee42d27aad4a5b907f97d45f277378efdbdd5ed9cbc6abf3ff745a"),
    "app/routers/venues.py": ("0f1efc20d48f00a43e3978333a604e920c60ee171408c5ee7b82aafabaf2dbed"),
    "app/schemas/auth.py": ("9148df73ecf8d47f5cf5da0e47e9f380b79e525907d14e4cbc48ec45dbc6bd75"),
    "app/schemas/base.py": ("42e3b529a7cf3fa3b458c8ff6a4e4dd351928908793ea8ce568423834c56f3e3"),
    "app/schemas/events.py": ("0a88b2eeb5a90f55a2820650eeb63347d9525488f44d26c39ef7afbd0989eb43"),
    "app/schemas/orders.py": ("334590e7b58db2f159311f90d9f89266dd25bbc6a0ed05f91d04a8a2a453eee5"),
    "app/schemas/seats.py": ("29f41b533139a1e56a764d4d402fb2686c829035a546d15bef7a1edf4d0528f9"),
    "app/schemas/venues.py": ("d30cdad9f127f93c9db4fe6da9d0105885ddf89287f90cc3621bd4f337fa9b71"),
    "app/services/events.py": ("fb9166add70fb19728f37480cb3bd13b64f648d6aa72675231673e78acb5eb86"),
    "app/services/holds.py": ("1a104cff02c4b6c7694de57912b3683d4b93845386ec16763a9506c1c224a90d"),
    "app/services/images.py": ("0f5a43da0c015b953a5eb7d746b5f2fb4b237558ece1858ad6e446133d877838"),
    "app/services/oauth.py": ("03223fde605855d3085b41252c8d5b672228b5037ed2edcc84f79a7d35c91bd1"),
    "app/services/orders.py": ("0d0bedd40d1dabfaf1fe7bd8a39c24490457adf5002dca13cc267ee4b43f4097"),
    "app/services/seats.py": ("f67f984dfdf82adf1f5367922a1b50f2df56ad5a82d7bb26f6596db72f2e86e0"),
    "app/services/tokens.py": ("67409632903d6e71dd086f47c60650686c2c1b09796f0dd1bc59b4a88f8cd7c7"),
    "app/services/users.py": ("7428c22f63d1bcb2f596ed59258b30c2ed7e7b6daba31bcfd46b4f64e2128543"),
    "app/services/venues.py": ("a9dcc1c32781a0445d76bb606e57fb99cb00f2522c8b30060ee1f7f1a025ad8e"),
    "migrations/env.py": ("557fd7140a6aff2869a3b312a7b190c2e14fb1982e1caafda051f5f9c5e45486"),
    "migrations/script.py.mako": (
        "e116bd1ede171249a074799e7926d327e321e3aa5c0bf41590025d97a4b6ae09"
    ),
    "migrations/versions/0001_catalog.py": (
        "9784a165fdd88e5e98c84049ee98e5615c65a30c84606ea11afb805cd0271382"
    ),
    "migrations/versions/0002_auth.py": (
        "96024f74f476dc870adcf30dd33e603d3ff31c20a78b85e1d444cb529b4825e4"
    ),
    "migrations/versions/0003_checkout.py": (
        "d9e748518fce765278d58b95209c6bc72f81afcdf843c2a9b64f04222980cdd2"
    ),
    "migrations/versions/0004_event_images.py": (
        "498e2f0f0874488517eacdfafd5a655000eb66d8aa9447f2ef5f69970b60c1a5"
    ),
    "alembic.ini": ("28c67b3799defd2d3e89eda71425a58965df393c074da9f4267b003c6e0da151"),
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


def _graded_files() -> dict[str, str]:
    out = {}
    for top in ("app", "migrations"):
        for p in sorted((GRADED / top).rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix in {".py", ".mako"}:
                out[p.relative_to(GRADED).as_posix()] = _digest(p)
    out["alembic.ini"] = _digest(GRADED / "alembic.ini")
    return out


def _ignore(directory: str, names: list[str]) -> set[str]:
    return {n for n in names if n in {"__pycache__", ".pytest_cache", ".pytest-tmp"}}


def _prepare(root: Path, mutant: Mutant | None) -> Path:
    shutil.copytree(GRADED / "app", root / "app", ignore=_ignore)
    shutil.copytree(GRADED / "migrations", root / "migrations", ignore=_ignore)
    shutil.copytree(TASK_DIR / "tests", root / "tests", ignore=_ignore)
    shutil.copy(GRADED / "alembic.ini", root / "alembic.ini")
    shutil.copy(TASK_DIR / "grader" / "devtrail_probe.py", root / "devtrail_probe.py")
    (root / "pytest.ini").write_text(PYTEST_INI, encoding="utf-8")
    if mutant is not None:
        for file, edits in ((mutant.file, mutant.edits), *mutant.extra):
            target = root / file
            source = target.read_text(encoding="utf-8").replace("\r\n", "\n")
            for old, new in edits:
                assert source.count(old) == 1, f"{file} no longer contains {old!r}"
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


def test_the_planted_bugs_apply_to_the_graded_app() -> None:
    """Every planted bug's edits find their text in grader/ticketly, exactly once."""
    for mutant in MUTANTS:
        for file, edits in ((mutant.file, mutant.edits), *mutant.extra):
            source = (GRADED / file).read_text(encoding="utf-8").replace("\r\n", "\n")
            for old, _ in edits:
                assert source.count(old) == 1, f"{mutant.id}: {file} no longer contains {old!r}"


def test_the_graded_app_is_unchanged() -> None:
    """Your tests are graded against grader/ticketly/ as given: keep it as it is."""
    changed = sorted(f for f, h in _graded_files().items() if GRADED_FILES.get(f) != h)
    missing = sorted(set(GRADED_FILES) - set(_graded_files()))
    assert not changed and not missing, (
        f"These files of grader/ticketly differ from the task's: {changed + missing}. Restore "
        f"them with `git checkout main -- tasks/{TASK_ID}/grader`."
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
    app_dbs = [name for name, db in databases.items() if db["lock_seats"] and db["insert_orders"]]
    assert app_dbs, (
        "The app's own queries must run on the test database: hold seats and check out through "
        "the API, with no fake session or repository in their place (the seats' SELECT ... FOR "
        "UPDATE and the order's INSERT never reached PostgreSQL)."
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
            f"takes about 4 s per run; each run may take {RUN_TIMEOUT} s, all of them "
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
