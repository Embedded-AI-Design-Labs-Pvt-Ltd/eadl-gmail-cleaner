"""Classify Gmail messages without double-counting exclusive categories.

Orthogonal filters (age, unread, size, duplicates) may overlap and are reported
separately. Their counts are not added into the exclusive category total.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from eadl_gmail_cleaner.gmail.models import (
    EXCLUSIVE_CATEGORIES,
    ORTHOGONAL_FILTERS,
    SUGGESTED_CLEANUP_CATEGORIES,
    CategoryStat,
    MessageView,
    ScanReport,
)

_PURCHASE_SUBJECT = re.compile(
    r"\b(receipt|invoice|order confirmation|your order|payment receipt|e-receipt)\b",
    re.IGNORECASE,
)
_SUBJECT_PREFIX = re.compile(r"^(re|fw|fwd)\s*:\s*", re.IGNORECASE)
_EMAIL_IN_FROM = re.compile(r"<([^>]+)>")
_YEAR = timedelta(days=365)

# Gmail system labels that match the scanner's exclusive categories.
_LABEL_CATEGORY = {
    "TRASH": "trash",
    "SPAM": "spam",
    "CATEGORY_PURCHASES": "purchases",
    "CATEGORY_FORUMS": "forums",
    "CATEGORY_SOCIAL": "social",
    "CATEGORY_UPDATES": "updates",
    "CATEGORY_PROMOTIONS": "promotions",
    "CATEGORY_PERSONAL": "primary",
}


def exclusive_category(labels: list[str], subject: str) -> str:
    label_set = set(labels)
    if "TRASH" in label_set:
        return "trash"
    if "SPAM" in label_set:
        return "spam"
    if "CATEGORY_PURCHASES" in label_set or _PURCHASE_SUBJECT.search(subject or ""):
        return "purchases"
    if "CATEGORY_FORUMS" in label_set:
        return "forums"
    if "CATEGORY_SOCIAL" in label_set:
        return "social"
    if "CATEGORY_UPDATES" in label_set:
        return "updates"
    if "CATEGORY_PROMOTIONS" in label_set:
        return "promotions"
    return "primary"


def age_flags(internal_ms: int | None, now: datetime) -> list[str]:
    if not internal_ms:
        return []
    moment = datetime.fromtimestamp(internal_ms / 1000, tz=timezone.utc)
    age = now - moment
    flags: list[str] = []
    if age >= _YEAR:
        flags.append("old_1y")
    if age >= 2 * _YEAR:
        flags.append("old_2y")
    if age >= 3 * _YEAR:
        flags.append("old_3y")
    if age >= 5 * _YEAR:
        flags.append("old_5y")
    return flags


def normalize_subject(subject: str) -> str:
    text = (subject or "").strip().lower()
    while True:
        updated = _SUBJECT_PREFIX.sub("", text).strip()
        if updated == text:
            return text
        text = updated


def sender_address(sender: str) -> str:
    match = _EMAIL_IN_FROM.search(sender or "")
    if match:
        return match.group(1).strip().lower()
    text = (sender or "").strip().lower()
    return text if "@" in text else ""


def mark_duplicates(messages: list[MessageView]) -> None:
    """Flag older copies. The newest message in each group stays unmarked."""
    by_header: dict[str, list[MessageView]] = {}
    by_near: dict[tuple[str, str], list[MessageView]] = {}
    for message in messages:
        if message.message_id_header:
            by_header.setdefault(message.message_id_header.strip().lower(), []).append(message)
        key = (message.sender_email, normalize_subject(message.subject))
        if key[0] and key[1]:
            by_near.setdefault(key, []).append(message)

    def flag_older(group: list[MessageView], *, near: bool) -> None:
        if len(group) < 2:
            return
        ordered = sorted(group, key=lambda item: item.date or "", reverse=True)
        for older in ordered[1:]:
            if near and not _similar_size(ordered[0].size_bytes, older.size_bytes):
                continue
            if "duplicate" not in older.flags:
                older.flags.append("duplicate")

    for group in by_header.values():
        flag_older(group, near=False)
    for group in by_near.values():
        flag_older(group, near=True)


def _similar_size(left: int, right: int) -> bool:
    if left <= 0 or right <= 0:
        return left == right
    baseline = max(left, right)
    return abs(left - right) / baseline <= 0.05


def overview_from_labels(profile: dict, labels: dict) -> dict:
    """Category counts from Gmail labels. This does not download message bodies."""
    categories = {name: {"count": 0, "bytes": None} for name in EXCLUSIVE_CATEGORIES}
    for label_id, category in _LABEL_CATEGORY.items():
        detail = labels.get(label_id) or {}
        categories[category]["count"] = int(detail.get("messagesTotal") or 0)
    total = int((profile or {}).get("messagesTotal") or 0)
    unread = int((labels.get("UNREAD") or {}).get("messagesTotal") or 0)
    read = max(total - unread, 0)
    inbox_count = int((labels.get("INBOX") or {}).get("messagesTotal") or 0)
    return {
        "scanned": total,
        "sizes_measured": False,
        "attachment_count": None,
        "categories": categories,
        "filters": {
            "unread": {"count": unread, "bytes": None},
            "read": {"count": read, "bytes": None},
        },
        "inbox": {"count": inbox_count, "bytes": None},
        "errors": [],
        "note": (
            f"This mailbox has {total:,} messages. "
            "Counts come from Gmail labels, and one message can appear in more than one row. "
            "Smaller rows are exact totals. Larger rows are estimated from a sample of recent messages."
        ),
    }


def is_suggested_cleanup(message) -> bool:
    """Spam, promotions, social, and forums that are safe to move without a review."""
    category = getattr(message, "primary_category", None)
    starred = getattr(message, "starred", None)
    important = getattr(message, "important", None)
    flags = getattr(message, "flags", None)
    if category is None and isinstance(message, dict):
        category = message.get("primary_category")
        starred = message.get("starred")
        important = message.get("important")
        flags = message.get("flags") or []
    return (
        category in SUGGESTED_CLEANUP_CATEGORIES
        and not starred
        and not important
        and "duplicate" not in (flags or [])
    )


def apply_message_flags(
    message: MessageView,
    *,
    now: datetime,
    internal_ms: int | None,
    large_message_bytes: int,
    large_attachment_bytes: int,
) -> None:
    message.primary_category = exclusive_category(message.label_ids, message.subject)
    flags: list[str] = []
    if "UNREAD" in message.label_ids:
        flags.append("unread")
    else:
        flags.append("read")
    flags.extend(age_flags(internal_ms, now))
    if message.size_bytes >= large_message_bytes:
        flags.append("large_message")
    if message.attachments:
        flags.append("has_attachment")
    if any(int(item.get("size_bytes") or 0) >= large_attachment_bytes for item in message.attachments):
        flags.append("large_attachment")
    message.flags = flags


def build_report(
    account_email: str,
    messages: list[MessageView],
    *,
    errors: list[str],
    history_id: str | None,
    scanned_at: str,
    incremental: bool = False,
) -> ScanReport:
    mark_duplicates(messages)
    categories = {name: CategoryStat() for name in EXCLUSIVE_CATEGORIES}
    filters = {name: CategoryStat() for name in ORTHOGONAL_FILTERS}
    attachment_count = 0
    savings_bytes = 0
    savings_count = 0
    trash_bytes = 0
    total_bytes = 0
    for message in messages:
        if message.primary_category not in categories:
            message.primary_category = "primary"
        categories[message.primary_category].count += 1
        categories[message.primary_category].bytes += message.size_bytes
        total_bytes += message.size_bytes
        attachment_count += len(message.attachments)
        if message.primary_category == "trash":
            trash_bytes += message.size_bytes
        for flag in message.flags:
            if flag in filters:
                filters[flag].count += 1
                filters[flag].bytes += message.size_bytes
        if is_suggested_cleanup(message):
            savings_bytes += message.size_bytes
            savings_count += 1
    return ScanReport(
        account_email=account_email,
        scanned=len(messages),
        total_bytes=total_bytes,
        attachment_count=attachment_count,
        categories=categories,
        filters=filters,
        potential_savings_bytes=savings_bytes,
        potential_savings_count=savings_count,
        trash_bytes=trash_bytes,
        errors=list(errors),
        history_id=history_id,
        scanned_at=scanned_at,
        messages=messages,
        incremental=incremental,
    )
