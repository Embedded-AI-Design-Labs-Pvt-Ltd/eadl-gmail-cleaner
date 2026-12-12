"""Activity log. Tokens and passwords are redacted before anything is written."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from eadl_gmail_cleaner.security.redact import redact


class ActivityLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, action: str, detail: str, *, account: str | None = None, level: str = "info") -> dict:
        event = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "account": account,
            "action": action,
            "detail": redact(detail),
            "level": level,
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event) + "\n")
        return event

    def read(self, account: str | None = None, limit: int = 200) -> list[dict]:
        if not self.path.exists():
            return []
        rows: list[dict] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if account and item.get("account") not in {account, None}:
                continue
            rows.append(item)
        return rows[-limit:]
