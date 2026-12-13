"""Move messages to Gmail Trash, or permanently delete mail that is already in Trash."""

from __future__ import annotations

from dataclasses import dataclass, field

from eadl_gmail_cleaner.errors import ArchiveNotVerified, ConfirmationRequired, IsolationError, MessageGone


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


def _is_trash(message: dict) -> bool:
    labels = message.get("label_ids") or []
    return message.get("primary_category") == "trash" or "TRASH" in labels


@dataclass
class DeleteResult:
    deleted: list[str] = field(default_factory=list)
    already_gone: list[str] = field(default_factory=list)
    action: str = "permanent_delete"

    def to_dict(self) -> dict:
        return {
            "deleted": list(self.deleted),
            "already_gone": list(self.already_gone),
            "action": self.action,
            "permanent_delete": True,
        }


def preview_permanent_delete(messages: list[dict], message_ids: list[str], *, require_trash: bool = True) -> dict:
    known = {item["id"]: item for item in messages}
    missing = [message_id for message_id in message_ids if message_id not in known]
    if missing:
        raise IsolationError("One or more messages are not in this account's scan.")
    selected = [known[message_id] for message_id in message_ids]
    blocked = [item["id"] for item in selected if require_trash and not _is_trash(item)]
    if blocked:
        raise IsolationError("Only messages already in Trash can be permanently deleted.")
    action = "Permanently delete from Trash" if require_trash else "Permanently delete without Trash"
    return {
        "count": len(selected),
        "bytes": sum(int(item.get("size_bytes") or 0) for item in selected),
        "action": action,
        "permanent_delete": True,
        "require_trash": require_trash,
        "subjects": [item.get("subject") or "" for item in selected[:20]],
    }


def execute_permanent_delete(delete_message, *, messages: list[dict], confirmed: bool, require_trash: bool = True) -> DeleteResult:
    if not confirmed:
        raise ConfirmationRequired("Nothing is permanently deleted until you choose Yes.")
    blocked = [str(item.get("id") or "") for item in messages if require_trash and not _is_trash(item)]
    if blocked:
        raise IsolationError("Only messages already in Trash can be permanently deleted.")
    result = DeleteResult()
    for item in messages:
        message_id = str(item["id"])
        try:
            delete_message(message_id)
        except MessageGone:
            result.already_gone.append(message_id)
            continue
        result.deleted.append(message_id)
    return result
