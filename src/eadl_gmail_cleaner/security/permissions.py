"""Restrict local archive directories to the current user."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path


def restrict_to_user(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        user = os.environ.get("USERNAME") or ""
        if not user:
            return
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)F"],
            check=False,
            capture_output=True,
            text=True,
        )
        return
    mode = stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR
    path.chmod(mode)
