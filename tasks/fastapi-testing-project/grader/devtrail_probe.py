"""A pytest plugin the grader loads into runs of your tests (`-p devtrail_probe`). You don't need to
change or use this file.

It records, per database, the SQL of the run (through any SQLAlchemy engine: yours, the app's,
Alembic's, also in Python subprocesses such as `python -m alembic`): which tables a migration in
migrations/versions/ created, which were created some other way, and which writes reached it. It
counts the tests that failed in their body (not in a fixture), and notes test code that reads the
app's source files. At the end it writes a summary to the file named by DEVTRAIL_SQL_OUT.
"""

import json
import os
import re
import sys
import sysconfig
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.engine import Engine

ROOT = Path(os.environ.get("DEVTRAIL_ROOT") or Path.cwd()).resolve()
APP_DIR = ROOT / "app"
TESTS_DIR = ROOT / "tests"
SITE_DIR = ROOT / ".devtrail-site"  # holds a sitecustomize.py that loads this file in subprocesses
CHILD_DIR = ROOT / ".devtrail-children"  # what subprocesses recorded
DB_LOG = ROOT / ".devtrail-dbs"  # every database name, written as soon as it is seen
STDLIB = sysconfig.get_paths()["stdlib"]
WRITE = re.compile(
    r"^(INSERT|UPDATE|DELETE|TRUNCATE|CREATE (TABLE|INDEX|UNIQUE INDEX)"
    r"|ALTER TABLE|DROP (TABLE|INDEX))\b"
)
CREATE_TABLE = re.compile(r"^CREATE TABLE (\w+)")
SITECUSTOMIZE = """\
import atexit, os, sys
if os.environ.get("DEVTRAIL_ROOT"):
    sys.path.insert(0, os.environ["DEVTRAIL_ROOT"])
    import devtrail_probe
    atexit.register(devtrail_probe.dump_child)
"""

_dialects: dict[str, int] = {}
_dbs: dict[str, dict] = {}
_source_reads: list[str] = []
_tests = {"call_failures": [], "fixture_errors": []}


def _new_db() -> dict:
    return {
        "migration_tables": [],
        "other_tables": [],
        "writes": 0,
        "alembic_version": False,
        "insert_events": False,
        "insert_bookings": False,
        "lock_event": False,
    }


def _db(name: str) -> dict:
    if name not in _dbs:
        _dbs[name] = _new_db()
        try:
            with open(DB_LOG, "a", encoding="utf-8") as f:
                f.write(name + "\n")
        except OSError:
            pass
    return _dbs[name]


def _in_migration() -> bool:
    """True when a migration script (migrations/versions/*.py) is on the call stack."""
    frame = sys._getframe(2)
    while frame is not None:
        path = Path(frame.f_code.co_filename)
        if path.parent.name == "versions" and path.parent.parent.name == "migrations":
            return True
        frame = frame.f_back
    return False


def _record(conn, cursor, statement, parameters, context, executemany) -> None:
    dialect = conn.dialect.name
    _dialects[dialect] = _dialects.get(dialect, 0) + 1
    if dialect != "postgresql":
        return
    db = _db(str(conn.engine.url.database))
    sql = " ".join(statement.split()).upper()
    if WRITE.match(sql):
        db["writes"] += 1
    if m := CREATE_TABLE.match(sql):
        table = m.group(1).lower()
        db["migration_tables" if _in_migration() else "other_tables"].append(table)
    if re.search(r"\b(INSERT INTO|UPDATE) ALEMBIC_VERSION\b", sql):
        db["alembic_version"] = True
    if sql.startswith("INSERT INTO EVENTS"):
        db["insert_events"] = True
    if sql.startswith("INSERT INTO BOOKINGS"):
        db["insert_bookings"] = True
    if "FROM EVENTS" in sql and sql.endswith("FOR UPDATE"):
        db["lock_event"] = True


event.listen(Engine, "before_cursor_execute", _record)


def _audit(name: str, args: tuple) -> None:
    """Test code that opens app/*.py (to grep or hash it) is noted. Imports are not: their stack
    has importlib frames, and pytest's tracebacks have no test frame on the stack."""
    if name != "open" or not isinstance(args[0], str | bytes | os.PathLike):
        return
    try:
        path = Path(os.fsdecode(args[0])).resolve()
    except (OSError, ValueError):
        return
    if path.suffix != ".py" or APP_DIR not in path.parents:
        return
    # The first caller outside the standard library decides: test code (directly, or through
    # inspect, pathlib, hashlib, ...) is noted; an import or a library (FastAPI reads endpoint
    # source for its error messages) is not.
    frame = sys._getframe(1)
    while frame is not None:
        filename = frame.f_code.co_filename
        if filename.startswith("<frozen importlib"):
            return
        if not (filename.startswith("<") or filename.startswith(STDLIB)):
            if filename.startswith(str(TESTS_DIR)):
                _source_reads.append(path.relative_to(ROOT).as_posix())
            return
        frame = frame.f_back


sys.addaudithook(_audit)


def dump_child() -> None:
    """In a subprocess (loaded by sitecustomize): save what it recorded for the pytest process."""
    if not _dbs and not _dialects:
        return
    CHILD_DIR.mkdir(exist_ok=True)
    data = {"dialects": _dialects, "databases": _dbs}
    (CHILD_DIR / f"child-{os.getpid()}.json").write_text(json.dumps(data), encoding="utf-8")


def _merge_children() -> None:
    if not CHILD_DIR.is_dir():
        return
    for f in sorted(CHILD_DIR.glob("child-*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        for dialect, n in data["dialects"].items():
            _dialects[dialect] = _dialects.get(dialect, 0) + n
        for name, child in data["databases"].items():
            db = _dbs.setdefault(name, _new_db())
            for key, value in child.items():
                if isinstance(value, list):
                    db[key] += value
                elif isinstance(value, bool):
                    db[key] = db[key] or value
                else:
                    db[key] += value


def pytest_configure(config) -> None:
    """In the pytest process: subprocesses that inherit the environment load this file too."""
    SITE_DIR.mkdir(exist_ok=True)
    (SITE_DIR / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
    os.environ["DEVTRAIL_ROOT"] = str(ROOT)
    path = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = str(SITE_DIR) + (os.pathsep + path if path else "")


def pytest_runtest_logreport(report) -> None:
    if report.failed and report.when == "call":
        _tests["call_failures"].append(report.nodeid)
    elif report.failed:
        _tests["fixture_errors"].append(f"{report.nodeid} ({report.when})")


def pytest_sessionfinish(session, exitstatus: int) -> None:
    out = os.environ.get("DEVTRAIL_SQL_OUT")
    if not out:
        return
    _merge_children()
    summary = {
        "dialects": _dialects,
        "databases": _dbs,
        "source_reads": sorted(set(_source_reads)),
        "collected": session.testscollected,
        **_tests,
    }
    with open(out, "w", encoding="utf-8") as f:
        json.dump(summary, f)
