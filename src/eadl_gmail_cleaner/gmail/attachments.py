"""Rank attachments that match the user's file-type rules."""

from __future__ import annotations

from pathlib import Path


def extension_of(filename: str) -> str:
    suffix = Path(filename or "").suffix.lower()
    if suffix == ".gz" and str(filename).lower().endswith(".tar.gz"):
        return ".tar.gz"
    return suffix


def gmail_larger_than(num_bytes: int) -> str:
    """Gmail's larger: operator. A whole number of megabytes is written as 5M, which Gmail accepts."""
    number = int(num_bytes)
    if number > 0 and number % 1_000_000 == 0:
        return f"larger:{number // 1_000_000}M"
    if number > 0 and number % 1_000 == 0:
        return f"larger:{number // 1_000}K"
    return f"larger:{number}"


def search_floors(preferred: int) -> list[int]:
    """Try the saved size first. If that matches nothing, try the next sizes that still mean large mail."""
    chosen = int(preferred)
    floors = [chosen] if chosen > 0 else []
    for step in (1_000_000, 500_000):
        if chosen > step:
            floors.append(step)
    return floors or [max(chosen, 0)]


def attachment_search_query(extensions: list[str], minimum_bytes: int) -> str:
    """Gmail search for messages that are large and have a matching filename."""
    names = []
    for item in extensions:
        token = str(item or "").lower().lstrip(".")
        if token:
            names.append(f"filename:{token}")
    clause = "(" + " OR ".join(names) + ")" if names else "has:attachment"
    return f"{gmail_larger_than(minimum_bytes)} {clause} -in:trash"


def matching_attachments(
    messages: list[dict],
    *,
    extensions: list[str],
    excluded_message_ids: set[str] | None = None,
) -> list[dict]:
    allowed = {item.lower() if item.startswith(".") else f".{item.lower()}" for item in extensions}
    excluded = excluded_message_ids or set()
    rows: list[dict] = []
    for message in messages:
        if message.get("id") in excluded:
            continue
        for index, attachment in enumerate(message.get("attachments") or []):
            filename = str(attachment.get("filename") or "")
            suffix = extension_of(filename)
            if allowed and suffix not in allowed:
                continue
            rows.append(
                {
                    "message_id": message.get("id"),
                    "thread_id": message.get("thread_id"),
                    "sender": message.get("sender"),
                    "subject": message.get("subject"),
                    "date": message.get("date"),
                    "filename": filename,
                    "mime_type": attachment.get("mime_type"),
                    "size_bytes": int(attachment.get("size_bytes") or 0),
                    "attachment_id": attachment.get("attachment_id"),
                    "part_index": index,
                    "starred": bool(message.get("starred")),
                    "important": bool(message.get("important")),
                }
            )
    rows.sort(key=lambda item: item["size_bytes"], reverse=True)
    return rows


def estimate_cloud_bytes(rows: list[dict]) -> int:
    return sum(int(item.get("size_bytes") or 0) for item in rows)
