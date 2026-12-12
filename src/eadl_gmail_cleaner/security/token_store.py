"""OAuth token storage.

Refresh tokens are stored in the operating system credential store:
Windows Credential Manager, macOS Keychain, or Linux Secret Service via keyring.
They are never written to a plaintext file.
"""

from __future__ import annotations

import json
from typing import Protocol

from eadl_gmail_cleaner.errors import SecureStorageError

SERVICE_NAME = "EADL Gmail Cleaner"


class TokenStore(Protocol):
    def save(self, email: str, payload: dict) -> None: ...

    def load(self, email: str) -> dict | None: ...

    def delete(self, email: str) -> None: ...


class MemoryTokenStore:
    """In-memory store for tests. It does not touch the disk."""

    def __init__(self) -> None:
        self._items: dict[str, dict] = {}

    def save(self, email: str, payload: dict) -> None:
        self._items[email.strip().lower()] = dict(payload)

    def load(self, email: str) -> dict | None:
        item = self._items.get(email.strip().lower())
        return dict(item) if item else None

    def delete(self, email: str) -> None:
        self._items.pop(email.strip().lower(), None)


class KeyringTokenStore:
    def __init__(self, service: str = SERVICE_NAME) -> None:
        self.service = service

    def save(self, email: str, payload: dict) -> None:
        try:
            import keyring
        except ImportError as exc:
            raise SecureStorageError("The operating system credential store is unavailable.") from exc
        try:
            keyring.set_password(self.service, email.strip().lower(), json.dumps(payload))
        except Exception as exc:  # keyring raises backend-specific errors
            raise SecureStorageError(
                "Could not save the Google sign-in token in the operating system credential store. "
                "Unlock Windows Credential Manager, macOS Keychain, or the Linux secret service and try again."
            ) from exc

    def load(self, email: str) -> dict | None:
        try:
            import keyring
        except ImportError as exc:
            raise SecureStorageError("The operating system credential store is unavailable.") from exc
        try:
            raw = keyring.get_password(self.service, email.strip().lower())
        except Exception as exc:
            raise SecureStorageError("Could not read the saved Google sign-in token.") from exc
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SecureStorageError("The saved sign-in token is unreadable. Reconnect the account.") from exc
        if not isinstance(data, dict):
            raise SecureStorageError("The saved sign-in token is unreadable. Reconnect the account.")
        return data

    def delete(self, email: str) -> None:
        try:
            import keyring
        except ImportError as exc:
            raise SecureStorageError("The operating system credential store is unavailable.") from exc
        try:
            keyring.delete_password(self.service, email.strip().lower())
        except Exception:
            # Missing entries are already the desired end state.
            return
