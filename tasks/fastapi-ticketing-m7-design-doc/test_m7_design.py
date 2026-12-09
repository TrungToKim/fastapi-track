"""Milestone 7: docs/DESIGN.md, checked by a rubric.

- every required section is there, with at least MIN_WORDS words and no placeholder text;
- every table of the real schema (the one your migrations build) is named;
- the concurrency section names the mechanism the app really uses to hold seats (a row lock, seen
  as SELECT ... FOR UPDATE in the app's SQL, or else a conditional write) and the isolation level
  its connections really run at.
"""

import re
from typing import Any

import pytest
from conftest import (
    QueryCounter,
    app_engine,
    buyer,
    fetch,
    make_event,
    organiser,
)

DOC_PATH = "docs/DESIGN.md"
SECTIONS = [
    "Data model",
    "Consistency and concurrency",
    "Idempotency",
    "Auth and security",
    "Failure modes",
    "What changes at scale",
]
MIN_WORDS = 100
PLACEHOLDER = re.compile(
    r"\b(TODO|TBD|FIXME|XXX|lorem ipsum)\b|<[a-z][a-z ]*>|\.\.\.\s*$|^\s*-\s*$", re.I | re.M
)
LOCK_WORDS = re.compile(
    r"FOR UPDATE|row[- ]level lock|row lock|lock(s|ed|ing)? the [\w ]*rows?", re.I
)
CONDITIONAL_WORDS = re.compile(
    r"conditional (write|update|insert)|ON CONFLICT|unique constraint", re.I
)


def _doc() -> str:
    from conftest import TASK_DIR

    path = TASK_DIR / DOC_PATH
    if not path.exists():
        pytest.fail(f"write {DOC_PATH}", pytrace=False)
    return path.read_text(encoding="utf-8")


def _sections() -> dict[str, str]:
    out: dict[str, str] = {}
    current = None
    for line in _doc().splitlines():
        heading = re.match(r"^##\s+(.+?)\s*#*\s*$", line)
        if heading:
            current = heading.group(1).strip()
            out[current] = ""
        elif current is not None:
            out[current] += line + "\n"
    return out


def _section(name: str) -> str:
    sections = _sections()
    for title, body in sections.items():
        if title.lower().startswith(name.lower()):
            return body
    pytest.fail(f"{DOC_PATH} needs a `## {name}` section; it has {list(sections)}", pytrace=False)


@pytest.mark.parametrize("name", SECTIONS)
def test_each_section_is_there_and_written(name: str) -> None:
    body = _section(name)
    words = re.findall(r"[A-Za-z0-9_'-]+", body)
    assert len(words) >= MIN_WORDS, (
        f"`## {name}` has {len(words)} words: explain the decision and why, in at least {MIN_WORDS}"
    )
    match = PLACEHOLDER.search(body)
    assert not match, f"`## {name}` still has placeholder text: {match.group(0)!r}"


async def test_every_table_of_the_schema_is_named(db_url: str) -> None:
    rows = await fetch(
        db_url,
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
        "AND tablename <> 'alembic_version' ORDER BY tablename",
    )
    tables = [r["tablename"] for r in rows]
    assert tables, "the migrations built no tables"
    doc = _doc()
    missing = [t for t in tables if not re.search(rf"(?<![\w]){re.escape(t)}(?![\w])", doc)]
    assert not missing, (
        f"{DOC_PATH} doesn't name these tables of your schema: {missing}. A design document "
        "covers every table the migrations create."
    )


ROW_LOCK = re.compile(r"\bFOR\s+(NO\s+KEY\s+)?UPDATE\b", re.IGNORECASE)


async def _hold_sql(api: Any, client: Any, db_url: str) -> list[str]:
    olu = await organiser(db_url, "olu-design@example.com")
    sections = [{"name": "S", "rows": ["A"], "seatsPerRow": 2, "priceCents": 100}]
    event = await make_event(client, olu, sections=sections, publish=True)
    seats = (await client.get(f"/events/{event['id']}/seats")).json()["items"]
    bea = await buyer(db_url, "bea-design@example.com")
    with QueryCounter(app_engine(api)) as counter:
        r = await client.post(
            f"/events/{event['id']}/holds", json={"seatIds": [seats[0]["id"]]}, headers=bea
        )
    assert r.status_code == 201, r.text
    return counter.statements


async def test_the_concurrency_section_names_the_real_mechanism(api, client, db_url) -> None:
    statements = await _hold_sql(api, client, db_url)
    body = _section("Consistency and concurrency")
    # FOR UPDATE (or FOR NO KEY UPDATE) serialises writers; FOR SHARE alone lets two holds
    # both read the seats as free.
    if any(ROW_LOCK.search(s) for s in statements):
        assert LOCK_WORDS.search(body), (
            "your holds lock rows (the app's SQL has SELECT ... FOR UPDATE): say so in the "
            "concurrency section, and why it keeps a seat from being sold twice"
        )
    else:
        assert CONDITIONAL_WORDS.search(body), (
            "your holds take no row lock: name the conditional write (or the unique constraint) "
            "that decides who gets a seat"
        )


async def test_the_concurrency_section_names_the_real_isolation_level(api) -> None:
    async with app_engine(api).connect() as conn:
        level = str(await conn.get_isolation_level()).replace("_", " ").upper()
    body = _section("Consistency and concurrency").upper().replace("_", " ")
    assert level in body, (
        f"the app's connections run at {level}: name that isolation level in the concurrency "
        "section (and why it is enough with the locks you take)"
    )
