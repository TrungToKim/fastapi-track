"""The .dockerignore: what never enters the build context (and so can never reach a layer)."""

import pytest
from docker_rules import dockerignore_matches

MUST_IGNORE = [
    "uploads/0123abcd.png",
    "tests/test_checkout.py",
    ".env",
    ".env.local",
    ".env.production",
    ".venv/bin/python",
    ".git/HEAD",
    "__pycache__/conftest.cpython-314.pyc",
    "app/__pycache__/main.cpython-314.pyc",
]
MUST_KEEP = [
    "app/main.py",
    "app/routers/events.py",
    "pyproject.toml",
    "uv.lock",
    "alembic.ini",
    "migrations/env.py",
    "migrations/versions/0001_events.py",
]


@pytest.mark.parametrize("path", MUST_IGNORE)
def test_left_out_of_the_build_context(dockerignore: list[str], path: str) -> None:
    assert dockerignore_matches(dockerignore, path), (
        f".dockerignore must exclude {path}: secrets (.env files), the local venv (built for your "
        "machine, not the image), Git history and bytecode caches stay out of the image. Note "
        "that `__pycache__` matches only at the top; `**/__pycache__` matches everywhere."
    )


@pytest.mark.parametrize("path", MUST_KEEP)
def test_needed_files_stay_in(dockerignore: list[str], path: str) -> None:
    assert not dockerignore_matches(dockerignore, path), (
        f".dockerignore excludes {path}, which the image needs"
    )
