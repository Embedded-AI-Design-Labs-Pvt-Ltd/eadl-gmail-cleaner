"""Log and error redaction. Passwords and tokens must not be written to disk."""

from __future__ import annotations

import re

_SECRET_PATTERNS = (
    re.compile(r"(?i)(refresh_token|access_token|id_token|client_secret|password)\"?\s*[:=]\s*\"?[^\"\s,}&]+"),
    re.compile(r"(?i)bearer\s+[a-z0-9\-._~+/]+=*"),
    re.compile(r"ya29\.[0-9A-Za-z\-_]+"),
)


def redact(text: str) -> str:
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[redacted]", cleaned)
    return cleaned


def safe_http_error(body: str, status: int) -> str:
    lowered = body.lower()
    if any(word in lowered for word in ("token", "secret", "password", "private_key")):
        return f"The sign-in service returned status {status}. No password was collected."
    compact = " ".join(body.split())
    if len(compact) > 240:
        compact = compact[:240] + "..."
    return f"The sign-in service returned status {status}: {compact}" if compact else f"The sign-in service returned status {status}."
