"""Startup configuration.

Customers never supply credentials.json. The desktop build only carries a public
OAuth client id and the EADL API address. Secrets stay on the secured backend.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from eadl_gmail_cleaner.config.paths import install_root
from eadl_gmail_cleaner.errors import AdminConfigurationError

PUBLIC_CONFIG_NAME = "packaged_public_config.json"
ADMIN_GUIDANCE = (
    "This installation does not include a verified EADL Google sign-in configuration. "
    "An EADL administrator must configure the publisher OAuth client and the secured API. "
    "Customers do not create a Google Cloud project, download credentials.json, or enter a Gmail password here."
)

BANNED_FILE_NAMES = {
    "credentials.json",
    "client_secret.json",
    "service-account.json",
    "service_account.json",
}


@dataclass
class ConfigStatus:
    ok: bool
    oauth_client_id: str
    api_base_url: str
    problems: list[str] = field(default_factory=list)
    admin_only: bool = True

    def raise_if_blocked(self) -> None:
        if not self.ok:
            raise AdminConfigurationError(" ".join(self.problems) or ADMIN_GUIDANCE)


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def load_public_config(package_dir: Path | None = None) -> dict:
    root = package_dir or install_root()
    packaged = _read_json(root / "resources" / PUBLIC_CONFIG_NAME)
    if not packaged:
        packaged = _read_json(root / PUBLIC_CONFIG_NAME)
    client_id = os.environ.get("EADL_OAUTH_CLIENT_ID", "").strip() or str(packaged.get("oauth_client_id") or "").strip()
    api_url = os.environ.get("EADL_API_BASE_URL", "").strip() or str(packaged.get("api_base_url") or "").strip()
    return {
        "oauth_client_id": client_id,
        "api_base_url": api_url.rstrip("/"),
        "publisher": packaged.get("publisher") or "Embedded AI Design Labs Pvt Ltd",
        "product": packaged.get("product") or "EADL AI Gmail Cleaner",
    }


def validate_api_url(url: str, *, allow_localhost: bool = False) -> list[str]:
    # Gmail sign-in talks to Google directly. The EADL API is only for cloud archive.
    if not url:
        return []
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        return []
    local = host in {"127.0.0.1", "localhost"}
    if allow_localhost and parsed.scheme == "http" and local:
        return []
    return ["The EADL API must be reached over HTTPS. An administrator configures this address."]


def _is_third_party_file(path: Path) -> bool:
    parts = path.parts
    if "_internal" in parts:
        rest = parts[parts.index("_internal") + 1 :]
        return not (rest and rest[0] in {"resources", "eadl_gmail_cleaner"})
    return any(part in {"site-packages", ".venv", "googleapiclient", "certifi"} for part in parts)


def find_bundled_secrets(root: Path) -> list[str]:
    """Detect real key files. Public CA bundles and third-party libraries are ignored."""
    hits: list[str] = []
    if not root.exists():
        return hits
    for path in root.rglob("*"):
        if not path.is_file() or _is_third_party_file(path):
            continue
        name = path.name.lower()
        if name in BANNED_FILE_NAMES or "service-account" in name:
            hits.append(str(path))
            continue
        if path.suffix.lower() not in {".json", ".pem"} or path.stat().st_size > 2_000_000:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if "PRIVATE KEY" in text or '"private_key"' in text:
            hits.append(str(path))
    return hits


def localhost_api_allowed() -> bool:
    return os.environ.get("EADL_ALLOW_LOCAL_API", "").strip() == "1"


def evaluate_startup(package_dir: Path | None = None, *, scan_root: Path | None = None) -> ConfigStatus:
    public = load_public_config(package_dir)
    problems: list[str] = []
    secrets_root = scan_root if scan_root is not None else (package_dir or install_root())
    secret_hits = find_bundled_secrets(secrets_root)
    if secret_hits:
        problems.append(
            "Secret material was found inside the application directory. "
            "Remove it and store secrets in the administrator secret manager."
        )
    if not public["oauth_client_id"]:
        problems.append("The EADL Google OAuth client id is not configured.")
    problems.extend(validate_api_url(public["api_base_url"], allow_localhost=localhost_api_allowed()))
    if problems:
        problems.append(ADMIN_GUIDANCE)
    return ConfigStatus(
        ok=not problems,
        oauth_client_id=public["oauth_client_id"],
        api_base_url=public["api_base_url"],
        problems=problems,
        admin_only=True,
    )


@dataclass
class UserSettings:
    privacy_accepted_at: str | None = None
    threshold_bytes: int = 1_000_000_000
    large_message_bytes: int = 5_000_000
    large_attachment_bytes: int = 10_000_000
    retention_days: int = 30
    attachment_extensions: list[str] = field(default_factory=lambda: default_extensions())
    active_email: str | None = None

    def to_dict(self) -> dict:
        return {
            "privacy_accepted_at": self.privacy_accepted_at,
            "threshold_bytes": self.threshold_bytes,
            "large_message_bytes": self.large_message_bytes,
            "large_attachment_bytes": self.large_attachment_bytes,
            "retention_days": self.retention_days,
            "attachment_extensions": list(self.attachment_extensions),
            "active_email": self.active_email,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "UserSettings":
        settings = cls()
        if not isinstance(data, dict):
            return settings
        if "refresh_token" in data or "access_token" in data or "password" in data:
            raise ValueError("Settings cannot store tokens or passwords")
        settings.privacy_accepted_at = data.get("privacy_accepted_at")
        settings.threshold_bytes = int(data.get("threshold_bytes") or settings.threshold_bytes)
        settings.large_message_bytes = int(data.get("large_message_bytes") or settings.large_message_bytes)
        settings.large_attachment_bytes = int(data.get("large_attachment_bytes") or settings.large_attachment_bytes)
        settings.retention_days = int(data.get("retention_days") or settings.retention_days)
        extensions = data.get("attachment_extensions")
        if isinstance(extensions, list) and extensions:
            settings.attachment_extensions = [str(item).lower() for item in extensions]
        active = data.get("active_email")
        settings.active_email = str(active) if active else None
        return settings


def default_extensions() -> list[str]:
    return [
        ".mp4", ".mov", ".avi", ".mkv", ".mpeg", ".mpg",
        ".ppt", ".pptx", ".pps", ".ppsx",
        ".pdf", ".doc", ".docx",
        ".zip", ".rar", ".7z", ".tar", ".gz",
    ]


def load_user_settings(path: Path) -> UserSettings:
    if not path.exists():
        return UserSettings()
    try:
        return UserSettings.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return UserSettings()


def save_user_settings(path: Path, settings: UserSettings) -> None:
    payload = settings.to_dict()
    if "refresh_token" in payload or "access_token" in payload:
        raise ValueError("Refusing to write tokens into settings")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
