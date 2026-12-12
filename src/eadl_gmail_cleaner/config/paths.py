"""Per-user paths. Tokens are never stored under these directories."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path


APP_DIR_NAME = "EADL Gmail Cleaner"


def user_data_root() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "EADL" / "GmailCleaner"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "EADL" / "GmailCleaner"
    return Path.home() / ".local" / "share" / "eadl-gmail-cleaner"


def install_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[1]


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def account_storage_dir(root: Path, email: str) -> Path:
    """Stable directory for one account. The email is not used as a path segment."""
    digest = hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()
    path = (root / "accounts" / digest).resolve()
    root_resolved = root.resolve()
    if path != root_resolved and root_resolved not in path.parents:
        raise ValueError("Account path escaped the data directory")
    return path
