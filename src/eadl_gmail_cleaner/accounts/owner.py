"""Date of birth and mobile number kept on this computer.

These details open the local account list. They are not sent to Google to
search for Gmail addresses.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

_MOBILE = re.compile(r"^\+?[0-9]{8,15}$")


def normalize_owner(date_of_birth: str, mobile: str, *, today: date | None = None) -> dict:
    """Validate the details the user typed. Raises ValueError with a message safe to show."""
    born = _parse_dob(date_of_birth, today or date.today())
    number = re.sub(r"[\s\-()]", "", (mobile or "").strip())
    if not _MOBILE.match(number):
        raise ValueError("Enter the mobile number registered with Gmail, using 8 to 15 digits.")
    return {"date_of_birth": born.isoformat(), "mobile": number}


def load_owner(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    try:
        return normalize_owner(str(raw.get("date_of_birth") or ""), str(raw.get("mobile") or ""))
    except ValueError:
        return None


def save_owner(path: Path, date_of_birth: str, mobile: str, *, today: date | None = None) -> dict:
    profile = normalize_owner(date_of_birth, mobile, today=today)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    return profile


def _parse_dob(value: str, today: date) -> date:
    text = (value or "").strip()
    try:
        born = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("Enter the date of birth as YYYY-MM-DD.") from exc
    if born > today:
        raise ValueError("The date of birth cannot be in the future.")
    if born.year < 1900:
        raise ValueError("Enter a date of birth from 1900 onward.")
    return born
