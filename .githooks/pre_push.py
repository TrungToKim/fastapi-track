"""DevTrail pre-push check for Python tracks: runs the tests of the task you are pushing.

Started by .githooks/pre-push through `uv run python`, on macOS, Linux and Git Bash on Windows.
Same behaviour as the Node tracks' pre-push.mjs.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

ZERO = re.compile(r"^0+$")
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
STOP_MESSAGE = "Push stopped: fix the failing tests, or push anyway with `git push --no-verify`."
# The command that pulls new tasks from the track's template repo (the task page fills in the
# owner and the track).
PULL_HINT = (
    "git pull --no-rebase --no-edit --allow-unrelated-histories -X theirs "
    "https://github.com/<owner>/<track> main"
)

Git = Callable[[list[str]], str]


def missing_task_message(task_id: str) -> str:
    return (
        f"This task isn't in your repo yet (no tasks/{task_id} folder). "
        f"Get new tasks first: {PULL_HINT} (see the task page for the exact command)."
    )


def default_branch_base(local_sha: str, git: Git) -> str:
    for ref in ("origin/HEAD", "origin/main", "origin/master"):
        try:
            base = git(["merge-base", local_sha, ref]).strip()
            if base:
                return base
        except Exception:  # try the next candidate
            continue
    return EMPTY_TREE


def tasks_to_test(ref_lines: Iterable[str], git: Git) -> list[str]:
    """Task ids to test for a push. `ref_lines` are the lines git gives a pre-push hook:
    "<local ref> <local sha> <remote ref> <remote sha>"."""
    ids: dict[str, None] = {}  # insertion-ordered set
    for line in ref_lines:
        parts = line.split()
        if len(parts) < 4:
            continue
        _, local_sha, remote_ref, remote_sha = parts[:4]
        if ZERO.match(local_sha):
            continue  # deleting a branch: nothing to test

        named = re.match(r"^refs/heads/task/(.+)$", remote_ref)
        if named:
            ids[named.group(1)] = None

        base = default_branch_base(local_sha, git) if ZERO.match(remote_sha) else remote_sha
        try:
            changed = git(["diff", "--name-only", "-z", "--diff-filter=d", base, local_sha])
        except Exception:
            changed = ""
        for path in changed.split("\0"):
            m = re.match(r"^tasks/([^/]+)/", path.strip())
            if m:
                ids[m.group(1)] = None
    return list(ids)


def _git(args: list[str]) -> str:
    r = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    if r.returncode != 0:
        raise RuntimeError(r.stderr)
    return r.stdout


def _load_test_task():
    path = Path(__file__).resolve().parent.parent / "scripts" / "test_task.py"
    spec = importlib.util.spec_from_file_location("devtrail_test_task", path)
    if spec is None or spec.loader is None or not path.exists():
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")
    try:
        data = sys.stdin.read()
    except Exception:
        # On purpose: if we cannot read the hook input, let the push through.
        # A broken hook must never block a push.
        data = ""
    ids = tasks_to_test([line for line in data.split("\n") if line.strip()], _git)
    if not ids:
        return 0

    missing = [task_id for task_id in ids if not Path("tasks", task_id).is_dir()]
    if missing:
        for task_id in missing:
            print(missing_task_message(task_id), file=sys.stderr)
        print("Push stopped. You can still push with `git push --no-verify`.", file=sys.stderr)
        return 1

    try:
        test_task = _load_test_task()
    except Exception:
        test_task = None
    if test_task is None:
        print("scripts/test_task.py is missing, so the tests were not run.")
        return 0

    failed = []
    for task_id in ids:
        if test_task.run_task_tests(task_id, Path.cwd(), quiet=True) == 0:
            print(f"✔ {task_id}", flush=True)
        else:
            print(f"✖ {task_id} (tests failed)", flush=True)
            failed.append(task_id)
    if failed:
        print(STOP_MESSAGE, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
