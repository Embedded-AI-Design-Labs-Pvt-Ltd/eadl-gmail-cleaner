"""Move messages to Gmail Trash. Permanent deletion is not implemented."""

from __future__ import annotations

from dataclasses import dataclass, field

from eadl_gmail_cleaner.errors import ArchiveNotVerified, ConfirmationRequired, IsolationError


@dataclass
class CleanupResult:
    trashed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    action: str = "trash"

    def to_dict(self) -> dict:
        return {"trashed": list(self.trashed), "skipped": list(self.skipped), "action": self.action}


def preview_cleanup(messages: list[dict], message_ids: list[str]) -> dict:
    known = {item["id"]: item for item in messages}
    missing = [message_id for message_id in message_ids if message_id not in known]
    if missing:
        raise IsolationError("One or more messages are not in this account's scan.")
    selected = [known[message_id] for message_id in message_ids]
    return {
        "count": len(selected),
        "bytes": sum(int(item.get("size_bytes") or 0) for item in selected),
        "action": "Move to Gmail Trash",
        "permanent_delete": False,
        "subjects": [item.get("subject") or "" for item in selected[:20]],
    }


def execute_trash(
    trash_message,
    *,
    message_ids: list[str],
    known_ids: set[str],
    confirmed: bool,
    verified_archive_ids: set[str],
    archive_required_ids: set[str],
) -> CleanupResult:
    if not confirmed:
        raise ConfirmationRequired("Cleanup stays paused until you choose Yes on the confirmation summary.")
    unknown = [message_id for message_id in message_ids if message_id not in known_ids]
    if unknown:
        raise IsolationError("One or more messages are not in this account's scan.")
    blocked = [message_id for message_id in message_ids if message_id in archive_required_ids and message_id not in verified_archive_ids]
    if blocked:
        raise ArchiveNotVerified(
            "These messages stay in Gmail because the archive you requested is not uploaded and verified yet."
        )
    result = CleanupResult()
    for message_id in message_ids:
        trash_message(message_id)
        result.trashed.append(message_id)
    return result
