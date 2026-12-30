"""Phase-aware progress for long validation commands, separate from JSON output."""

import sys
from collections.abc import Callable

Progress = Callable[[str, int, int], None]


def report_progress(phase: str, done: int, total: int) -> None:
    if total > 1 and (done == 1 or done % 100 == 0 or done == total):
        print(f"{phase} {done}/{total}", file=sys.stderr, flush=True)
