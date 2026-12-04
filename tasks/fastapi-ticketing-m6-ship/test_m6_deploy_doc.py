"""Milestone 6: docs/DEPLOY.md, the steps someone else follows to deploy and roll back Ticketly."""

import re

import pytest
from conftest import TASK_DIR

DOC = TASK_DIR / "docs" / "DEPLOY.md"
SECTIONS = ["Build", "Configuration", "Deploy", "Migrations", "Rollback", "Verify"]
MIN_WORDS = 40
PLACEHOLDER = re.compile(r"\b(TODO|TBD|FIXME|XXX|lorem ipsum)\b|<[a-z ]+>|\.\.\.\s*$", re.I | re.M)


def _sections() -> dict[str, str]:
    if not DOC.exists():
        pytest.fail(f"write {DOC.relative_to(TASK_DIR)}", pytrace=False)
    out: dict[str, str] = {}
    current = None
    for line in DOC.read_text(encoding="utf-8").splitlines():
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
    pytest.fail(
        f"docs/DEPLOY.md needs a `## {name}` section; it has {list(sections)}", pytrace=False
    )


@pytest.mark.parametrize("name", SECTIONS)
def test_each_section_is_there_and_written(name: str) -> None:
    body = _section(name)
    words = re.findall(r"\w+", body)
    assert len(words) >= MIN_WORDS, (
        f"`## {name}` has {len(words)} words: write at least {MIN_WORDS}, the steps someone else "
        "could follow at 2 a.m."
    )
    assert not PLACEHOLDER.search(body), f"`## {name}` still has placeholder text"


def test_configuration_names_the_required_secrets() -> None:
    body = _section("Configuration")
    for name in ["DATABASE_URL", "JWT_SECRET"]:
        assert name in body, f"Configuration must name {name}"
    assert re.search(r"secret", body, re.I), "say where the secrets live (not in the image)"


def test_migrations_run_once_before_the_app() -> None:
    body = _section("Migrations") + _section("Deploy")
    assert "alembic upgrade head" in body, "say how the schema is migrated: alembic upgrade head"
    assert re.search(r"\bmigrate\b", body), "name the one-shot migrate step"


def test_rollback_says_how_and_what_happens_to_the_schema() -> None:
    body = _section("Rollback")
    assert re.search(r"previous|earlier|last good", body, re.I), (
        "Rollback: start the previous image (by its tag)"
    )
    assert re.search(r"migration|schema|downgrade", body, re.I), (
        "Rollback: say what happens to the schema (backward-compatible migrations, or a downgrade)"
    )


def test_verify_checks_readiness() -> None:
    assert "/readyz" in _section("Verify"), "Verify: check /readyz on the new containers"
