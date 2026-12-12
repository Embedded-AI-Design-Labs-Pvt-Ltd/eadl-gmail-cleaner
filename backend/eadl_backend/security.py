"""Session tokens and signed payment webhooks."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64_json(value: dict) -> str:
    return _b64(json.dumps(value, separators=(",", ":")).encode("utf-8"))


def encode_jwt(payload: dict, secret: str) -> str:
    header = _b64_json({"alg": "HS256", "typ": "JWT"})
    body = _b64_json(payload)
    signature = hmac.new(secret.encode("utf-8"), f"{header}.{body}".encode("ascii"), hashlib.sha256).digest()
    return f"{header}.{body}.{_b64(signature)}"


def decode_jwt(token: str, secret: str, *, now: int | None = None) -> dict:
    try:
        header, body, signature = token.split(".")
    except ValueError as exc:
        raise PermissionError("Session token is not valid.") from exc
    expected = hmac.new(secret.encode("utf-8"), f"{header}.{body}".encode("ascii"), hashlib.sha256).digest()
    actual = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
    if not hmac.compare_digest(expected, actual):
        raise PermissionError("Session token is not valid.")
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    moment = int(time.time()) if now is None else now
    if int(payload.get("exp") or 0) < moment:
        raise PermissionError("Session token has expired.")
    return payload


def sign_webhook(body: bytes, secret: str, timestamp: int) -> str:
    digest = hmac.new(secret.encode("utf-8"), f"{timestamp}.".encode("ascii") + body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def verify_webhook(body: bytes, header: str, secret: str, *, now: int, tolerance: int = 300) -> dict[str, Any]:
    parts = {}
    for piece in (header or "").split(","):
        if "=" in piece:
            key, value = piece.split("=", 1)
            parts[key.strip()] = value.strip()
    try:
        timestamp = int(parts["t"])
    except (KeyError, ValueError) as exc:
        raise PermissionError("Payment webhook signature is missing.") from exc
    if abs(now - timestamp) > tolerance:
        raise PermissionError("Payment webhook is outside the accepted time window.")
    expected = hmac.new(secret.encode("utf-8"), f"{timestamp}.".encode("ascii") + body, hashlib.sha256).hexdigest()
    provided = parts.get("v1") or ""
    if not hmac.compare_digest(expected, provided):
        raise PermissionError("Payment webhook signature does not match.")
    return json.loads(body.decode("utf-8"))
