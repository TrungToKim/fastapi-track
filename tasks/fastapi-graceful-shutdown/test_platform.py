"""The shutdown tests send SIGTERM, which Windows doesn't have: they are skipped there. This test
makes sure the task can't pass on Windows with nothing tested."""

import sys


def test_runs_where_sigterm_exists() -> None:
    assert sys.platform != "win32", (
        "This task sends SIGTERM to a real process, and Windows has no SIGTERM: the shutdown "
        "tests were skipped. Run it under WSL, macOS or Linux."
    )
