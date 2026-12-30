"""Publish a completed export without replacing an earlier one."""

import time
from pathlib import Path

from .reconstruct import ToolchainError


def publish_new(staged: Path, destination: Path) -> None:
    # A Windows file scanner can briefly hold an open handle without
    # FILE_SHARE_DELETE. Do not lose a whole corpus run to a short lock.
    for delay in (0.05, 0.1, 0.2, 0.4, 0.8, 0):
        if destination.exists() or destination.is_symlink():
            raise ToolchainError(f"output path already exists: {destination}")
        try:
            staged.rename(destination)
            return
        except PermissionError as error:
            if not delay or getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)
