"""Up to ten isolated Gmail accounts. Tokens are not stored in the account file."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from eadl_gmail_cleaner.errors import AccountLimitError, IsolationError

MAX_ACCOUNTS = 10
_EMAIL = re.compile(r"^[^@\s/\\]+@[^@\s/\\]+\.[^@\s/\\]+$")


@dataclass
class Account:
    email: str
    display_name: str = ""
    status: str = "connected"
    connected_at: str = ""
    history_id: str | None = None
    last_scan_at: str | None = None
    scopes: list[str] | None = None

    def to_dict(self) -> dict:
        data = asdict(self)
        data.pop("scopes", None)
        data["scopes"] = list(self.scopes or [])
        return data


def normalize_email(email: str) -> str:
    cleaned = email.strip().lower()
    if not _EMAIL.match(cleaned):
        raise ValueError("Enter the Gmail address you use with Google. EADL does not ask for the password.")
    return cleaned


class AccountManager:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.accounts: dict[str, Account] = {}
        self.active_email: str | None = None
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if "refresh_token" in json.dumps(raw):
            raise IsolationError("Account registry must not contain OAuth tokens.")
        for item in raw.get("accounts") or []:
            if not isinstance(item, dict) or "email" not in item:
                continue
            account = Account(
                email=normalize_email(item["email"]),
                display_name=str(item.get("display_name") or ""),
                status=str(item.get("status") or "connected"),
                connected_at=str(item.get("connected_at") or ""),
                history_id=item.get("history_id"),
                last_scan_at=item.get("last_scan_at"),
                scopes=list(item.get("scopes") or []),
            )
            self.accounts[account.email] = account
        active = raw.get("active_email")
        if active and normalize_email(str(active)) in self.accounts:
            self.active_email = normalize_email(str(active))

    def save(self) -> None:
        payload = {
            "active_email": self.active_email,
            "accounts": [account.to_dict() for account in self.accounts.values()],
        }
        blob = json.dumps(payload)
        if "refresh_token" in blob or "access_token" in blob:
            raise IsolationError("Refusing to persist tokens in the account registry.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def list_accounts(self) -> list[Account]:
        return sorted(self.accounts.values(), key=lambda account: account.email)

    def get(self, email: str) -> Account:
        key = normalize_email(email)
        if key not in self.accounts:
            raise IsolationError("That Gmail account is not connected in this installation.")
        return self.accounts[key]

    def add(self, email: str, *, display_name: str = "", connected_at: str = "", scopes: list[str] | None = None) -> Account:
        key = normalize_email(email)
        if key not in self.accounts and len(self.accounts) >= MAX_ACCOUNTS:
            raise AccountLimitError(f"EADL AI Gmail Cleaner supports up to {MAX_ACCOUNTS} Gmail accounts.")
        account = self.accounts.get(key) or Account(email=key)
        account.display_name = display_name or account.display_name
        account.status = "connected"
        account.connected_at = connected_at or account.connected_at
        account.scopes = list(scopes or account.scopes or [])
        self.accounts[key] = account
        self.active_email = key
        self.save()
        return account

    def remove(self, email: str) -> str:
        key = normalize_email(email)
        if key not in self.accounts:
            raise IsolationError("That Gmail account is not connected in this installation.")
        del self.accounts[key]
        if self.active_email == key:
            self.active_email = next(iter(self.accounts), None)
        self.save()
        return key

    def switch(self, email: str) -> Account:
        account = self.get(email)
        self.active_email = account.email
        self.save()
        return account

    def mark(self, email: str, *, status: str | None = None, history_id: str | None = None, last_scan_at: str | None = None) -> Account:
        account = self.get(email)
        if status is not None:
            account.status = status
        if history_id is not None:
            account.history_id = history_id
        if last_scan_at is not None:
            account.last_scan_at = last_scan_at
        self.save()
        return account
