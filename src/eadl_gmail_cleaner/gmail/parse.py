"""Parse Gmail API message resources into MessageView records."""

from __future__ import annotations

import base64
from datetime import datetime, timezone

from eadl_gmail_cleaner.gmail.classifier import apply_message_flags, sender_address
from eadl_gmail_cleaner.gmail.models import MessageView


def _headers(payload: dict) -> dict[str, str]:
    found: dict[str, str] = {}
    for item in payload.get("headers") or []:
        name = str(item.get("name") or "").lower()
        if name and name not in found:
            found[name] = str(item.get("value") or "")
    return found


def _walk_attachments(payload: dict, found: list[dict]) -> None:
    filename = payload.get("filename") or ""
    body = payload.get("body") or {}
    attachment_id = body.get("attachmentId")
    size = int(body.get("size") or 0)
    if filename or attachment_id:
        found.append(
            {
                "filename": filename or "attachment",
                "mime_type": payload.get("mimeType") or "application/octet-stream",
                "size_bytes": size,
                "attachment_id": attachment_id,
                "part_id": payload.get("partId"),
            }
        )
    for part in payload.get("parts") or []:
        _walk_attachments(part, found)


def parse_gmail_message(
    raw: dict,
    *,
    now: datetime,
    large_message_bytes: int,
    large_attachment_bytes: int,
) -> MessageView:
    payload = raw.get("payload") or {}
    headers = _headers(payload)
    labels = list(raw.get("labelIds") or [])
    internal = int(raw.get("internalDate") or 0)
    date_iso = None
    if internal:
        date_iso = datetime.fromtimestamp(internal / 1000, tz=timezone.utc).isoformat()
    elif headers.get("date"):
        date_iso = headers["date"]
    attachments: list[dict] = []
    _walk_attachments(payload, attachments)
    sender = headers.get("from") or ""
    message = MessageView(
        id=str(raw["id"]),
        thread_id=str(raw.get("threadId") or ""),
        history_id=str(raw.get("historyId") or "") or None,
        subject=headers.get("subject") or "(no subject)",
        sender=sender,
        sender_email=sender_address(sender),
        date=date_iso,
        size_bytes=int(raw.get("sizeEstimate") or 0),
        label_ids=labels,
        snippet=str(raw.get("snippet") or ""),
        message_id_header=headers.get("message-id"),
        attachments=attachments,
        starred="STARRED" in labels,
        important="IMPORTANT" in labels,
    )
    apply_message_flags(
        message,
        now=now,
        internal_ms=internal or None,
        large_message_bytes=large_message_bytes,
        large_attachment_bytes=large_attachment_bytes,
    )
    return message


def decode_attachment_data(data: str) -> bytes:
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))
