"""DevTrail task test runner for Python tracks. Needs only uv (it brings Python and the packages).

    uv run task <task-id>   runs the tests of one task
    uv run task             runs the tests of every task, one task at a time

Each task runs in its own pytest process. Tasks are separate folders that may use the same module
names (for example an `app` package in every task), and pytest imports a task's code from its
folder (tasks/<task-id>/). It also turns on the test check before each push
(git config core.hooksPath .githooks) when it isn't on yet.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

TASK_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SKIP_DIRS = {"__pycache__", ".venv", "node_modules", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
HOOKS_PATH = ".githooks"


def is_test_file(name: str) -> bool:
    """pytest's default test file names: test_*.py and *_test.py."""
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def list_task_tests(task_id: str, root: Path | None = None) -> list[str]:
    """Test files of tasks/<task_id>, relative to root with forward slashes, sorted.

    Empty when the folder is missing.
    """
    root = root or Path.cwd()
    task_dir = root / "tasks" / task_id
    if not task_dir.is_dir():
        return []
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(task_dir):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if is_test_file(name):
                out.append(Path(dirpath, name).relative_to(root).as_posix())
    return sorted(out)


def list_task_ids(root: Path | None = None) -> list[str]:
    """Task ids (folders under tasks/), sorted."""
    tasks = (root or Path.cwd()) / "tasks"
    if not tasks.is_dir():
        return []
    return sorted(p.name for p in tasks.iterdir() if p.is_dir() and p.name not in SKIP_DIRS)


def pytest_args(task_id: str) -> list[str]:
    """Arguments after `python` that run one task's tests (no .pytest_cache in the repo)."""
    return ["-m", "pytest", f"tasks/{task_id}", "-p", "no:cacheprovider"]


def run_task_tests(task_id: str, root: Path | None = None, quiet: bool = False) -> int:
    """Runs the tests of one task in its own pytest process. Returns the exit status.

    1 when the task has no test files.
    """
    root = root or Path.cwd()
    if not list_task_tests(task_id, root):
        print(f"No test files in tasks/{task_id}.", file=sys.stderr)
        return 1
    args = [sys.executable, *pytest_args(task_id)]
    if quiet:
        args.append("-q")
    return subprocess.run(args, cwd=root, check=False).returncode


def ensure_hooks(root: Path | None = None) -> None:
    """Turns on the pre-push test check in a git repo not using .githooks yet. Never fails."""
    root = root or Path.cwd()
    if not (root / HOOKS_PATH / "pre-push").exists():
        return
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != root.resolve():
            return
        current = subprocess.run(
            ["git", "config", "--get", "core.hooksPath"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if current.stdout.strip() == HOOKS_PATH:
            return
        subprocess.run(["git", "config", "core.hooksPath", HOOKS_PATH], cwd=root, check=False)
        print("Turned on the test check before each push (git config core.hooksPath .githooks).")
    except OSError:
        return  # no git on PATH: nothing to turn on


def utf8_output() -> None:
    """✔ and ✖ print on every console (Windows pipes default to a legacy code page)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    utf8_output()
    args = sys.argv[1:] if argv is None else argv
    root = Path.cwd()
    ensure_hooks(root)
    ids = args or list_task_ids(root)
    if not ids:
        print("No tasks found. Usage: uv run task <task-id>", file=sys.stderr)
        return 1
    for task_id in ids:
        if not TASK_ID.match(task_id) or not (root / "tasks" / task_id).is_dir():
            print(f"No tasks/{task_id} folder. Check the task id.", file=sys.stderr)
            return 1
    if len(ids) == 1:
        return run_task_tests(ids[0], root)
    failed = []
    for task_id in ids:
        print(f"\n=== {task_id}", flush=True)
        if run_task_tests(task_id, root, quiet=True) != 0:
            failed.append(task_id)
    print()
    for task_id in ids:
        print(f"{'✖' if task_id in failed else '✔'} {task_id}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
