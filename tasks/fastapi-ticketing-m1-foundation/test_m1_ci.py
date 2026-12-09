"""Milestone 1: a CI workflow that lints, type checks and tests against a PostgreSQL service.

The file is parsed, not run: GitHub runs it when it sits in a repo's root .github/workflows/.
"""

import re
from typing import Any

import pytest
import yaml
from conftest import TASK_DIR
from sqlalchemy.engine import make_url

WORKFLOWS = TASK_DIR / ".github" / "workflows"


def _workflow() -> dict[str, Any]:
    files = (
        sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")]) if WORKFLOWS.is_dir() else []
    )
    if len(files) != 1:
        pytest.fail(
            f"expected exactly one workflow file in {WORKFLOWS.relative_to(TASK_DIR)}/, "
            f"found {[f.name for f in files]}",
            pytrace=False,
        )
    data = yaml.safe_load(files[0].read_text(encoding="utf-8"))
    assert isinstance(data, dict), "the workflow must be a YAML mapping"
    return data


def _triggers(workflow: dict[str, Any]) -> set[str]:
    # YAML 1.1 reads a bare `on` key as the boolean True.
    on = workflow.get("on", workflow.get(True))
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return {str(x) for x in on}
    if isinstance(on, dict):
        return {str(k) for k in on}
    return set()


def _test_job(workflow: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    jobs = workflow.get("jobs")
    assert isinstance(jobs, dict) and jobs, "the workflow needs a `jobs` mapping"
    for name, job in jobs.items():
        if isinstance(job, dict) and isinstance(job.get("services"), dict):
            for service in job["services"].values():
                if isinstance(service, dict) and str(service.get("image", "")).startswith(
                    "postgres:"
                ):
                    return str(name), job
    pytest.fail(
        "no job has a PostgreSQL service: add `services:` with an `image: postgres:<version>`",
        pytrace=False,
    )


def _runs(job: dict[str, Any]) -> list[str]:
    steps = job.get("steps")
    assert isinstance(steps, list) and steps, "the test job needs steps"
    return [str(s.get("run", "")) for s in steps if isinstance(s, dict)]


def test_the_workflow_runs_on_push_and_pull_request() -> None:
    triggers = _triggers(_workflow())
    assert {"push", "pull_request"} <= triggers, f"run on push and pull_request, got {triggers}"


def test_the_test_job_installs_the_locked_dependencies() -> None:
    _, job = _test_job(_workflow())
    steps = [s for s in job["steps"] if isinstance(s, dict)]
    uses = [str(s.get("uses", "")) for s in steps]
    assert any(u.startswith("actions/checkout@") for u in uses), f"check out the code: {uses}"
    assert any(u.startswith("astral-sh/setup-uv@") for u in uses), f"install uv: {uses}"
    for u in uses:
        if u:
            assert re.fullmatch(r"[\w.-]+/[\w.-]+(/[\w./-]+)?@[\w.-]+", u), (
                f"pin every action to a version or commit: {u!r}"
            )
    runs = " ".join(_runs(job))
    assert re.search(r"uv sync\b[^\n]*--(locked|frozen)", runs), (
        "install exactly the versions in uv.lock: `uv sync --locked` (or --frozen)"
    )


@pytest.mark.parametrize(
    ("what", "pattern"),
    [
        ("lint", r"ruff check"),
        ("format check", r"ruff format\b[^\n]*--check"),
        ("type check", r"\bmypy\b"),
        ("tests", r"\bpytest\b|uv run task\b"),
    ],
)
def test_the_test_job_runs(what: str, pattern: str) -> None:
    _, job = _test_job(_workflow())
    runs = _runs(job)
    assert any(re.search(pattern, r) for r in runs), (
        f"the job with the PostgreSQL service must run the {what} ({pattern}): {runs}"
    )


CHECKS = r"ruff check|ruff format|\bmypy\b|\bpytest\b|uv run task\b"


def test_the_checks_can_fail_the_job() -> None:
    _, job = _test_job(_workflow())
    assert "continue-on-error" not in job and "if" not in job, (
        "the test job must always run and must fail the workflow: no `if:` or "
        "`continue-on-error` on it"
    )
    for step in job["steps"]:
        if not isinstance(step, dict) or not re.search(CHECKS, str(step.get("run", ""))):
            continue
        name = step.get("name") or step.get("run")
        assert not step.get("continue-on-error"), f"{name!r}: no continue-on-error on a check"
        assert "if" not in step, f"{name!r}: a check runs on every push, without `if:`"
        run = str(step["run"])
        assert "||" not in run and not re.search(r";\s*(true|exit 0)\s*$", run, re.M), (
            f"{name!r}: `||` (or a trailing `; true`) can turn a failing check green: let it fail"
        )


def test_the_tests_reach_the_postgres_service() -> None:
    workflow = _workflow()
    _, job = _test_job(workflow)
    services = job["services"]
    name, postgres = next(
        (n, s) for n, s in services.items() if str(s.get("image", "")).startswith("postgres:")
    )
    env: dict[str, Any] = {**(workflow.get("env") or {}), **(job.get("env") or {})}
    for step in job["steps"]:
        if isinstance(step, dict) and re.search(r"\bpytest\b|uv run task\b", str(step.get("run"))):
            env.update(step.get("env") or {})
    url_text = env.get("DATABASE_URL")
    assert isinstance(url_text, str), "set DATABASE_URL for the tests (workflow, job or step env)"
    url = make_url(url_text)
    assert url.drivername == "postgresql+asyncpg", f"DATABASE_URL must use asyncpg: {url_text}"
    if "container" in job:
        # A job in a container reaches the service by its name, on the container port.
        assert url.host == name and (url.port or 5432) == 5432, url_text
        return
    published = {}
    for mapping in postgres.get("ports") or []:
        host_port, _, container_port = str(mapping).rpartition(":")
        published[int(container_port)] = int(host_port.rpartition(":")[2] or container_port)
    assert 5432 in published, f"publish the service's port 5432 (`ports:`), got {postgres}"
    assert url.host in {"127.0.0.1", "localhost"} and url.port == published[5432], (
        f"the job runs on the runner, so the service is at 127.0.0.1:{published[5432]}: "
        f"DATABASE_URL is {url_text}"
    )
    service_env = postgres.get("env") or {}
    for key, part in [("POSTGRES_USER", url.username), ("POSTGRES_PASSWORD", url.password)]:
        if key in service_env:
            assert str(service_env[key]) == part, f"{key} and DATABASE_URL disagree"
    options = str(postgres.get("options", ""))
    assert "--health-cmd" in options, (
        "give the service a health check (options: --health-cmd ...), so the steps wait for it"
    )
