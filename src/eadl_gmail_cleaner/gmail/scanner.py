"""Full and incremental mailbox scans."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

from eadl_gmail_cleaner.gmail.classifier import build_report, exclusive_category
from eadl_gmail_cleaner.gmail.models import MessageView, ScanReport
from eadl_gmail_cleaner.gmail.paging import FULL_SCAN_QUERY, collect_message_ids, parse_history_page
from eadl_gmail_cleaner.gmail.parse import parse_gmail_message


class HistoryExpired(Exception):
    """The stored history id is too old. The caller runs a full scan."""


ProgressFn = Callable[[int, int, str], None]


def scan_mailbox(
    api,
    *,
    account_email: str,
    now: datetime | None = None,
    previous: ScanReport | None = None,
    full: bool = False,
    large_message_bytes: int = 5_000_000,
    large_attachment_bytes: int = 10_000_000,
    progress: ProgressFn | None = None,
    pause: Callable[[], None] | None = None,
) -> ScanReport:
    moment = now or datetime.now(timezone.utc)
    scanned_at = moment.isoformat()
    if previous and previous.history_id and not full:
        try:
            return _incremental(
                api,
                previous,
                now=moment,
                scanned_at=scanned_at,
                large_message_bytes=large_message_bytes,
                large_attachment_bytes=large_attachment_bytes,
                progress=progress,
            )
        except HistoryExpired:
            pass
    return _full(
        api,
        account_email=account_email,
        now=moment,
        scanned_at=scanned_at,
        large_message_bytes=large_message_bytes,
        large_attachment_bytes=large_attachment_bytes,
        progress=progress,
        pause=pause,
    )


def _full(api, *, account_email, now, scanned_at, large_message_bytes, large_attachment_bytes, progress, pause) -> ScanReport:
    def list_page(query: str, token: str | None, max_results: int) -> dict:
        if pause:
            pause()
        return api.list_messages(query, token, max_results)

    ids = collect_message_ids(list_page, query=FULL_SCAN_QUERY)
    messages: list[MessageView] = []
    errors: list[str] = []
    total = len(ids)
    history_id = None
    try:
        profile = api.get_profile()
        history_id = str(profile.get("historyId") or "") or None
    except Exception as exc:  # profile is helpful but not required to classify mail
        errors.append(f"profile: {exc}")
    for index, message_id in enumerate(ids, start=1):
        if progress:
            progress(index, total, f"Reading message {index} of {total}")
        try:
            raw = api.get_message(message_id)
            messages.append(
                parse_gmail_message(
                    raw,
                    now=now,
                    large_message_bytes=large_message_bytes,
                    large_attachment_bytes=large_attachment_bytes,
                )
            )
        except Exception as exc:
            errors.append(f"message {message_id}: {exc}")
    return build_report(
        account_email,
        messages,
        errors=errors,
        history_id=history_id,
        scanned_at=scanned_at,
        incremental=False,
    )


def _incremental(api, previous: ScanReport, *, now, scanned_at, large_message_bytes, large_attachment_bytes, progress) -> ScanReport:
    events: list[dict] = []
    token = None
    while True:
        try:
            page = api.history_list(previous.history_id, token)
        except HistoryExpired:
            raise
        except Exception as exc:
            status = getattr(exc, "status", None)
            if status == 404:
                raise HistoryExpired(str(exc)) from exc
            raise
        parsed, token = parse_history_page(page)
        events.extend(parsed)
        if not token:
            new_history = str(page.get("historyId") or previous.history_id)
            break
    by_id = {message.id: message for message in previous.messages}
    errors = list(previous.errors)
    adds = [event["id"] for event in events if event["type"] == "add"]
    total = max(len(adds), 1)
    for index, message_id in enumerate(adds, start=1):
        if progress:
            progress(index, total, f"Updating message {index} of {len(adds)}")
        try:
            raw = api.get_message(message_id)
            by_id[message_id] = parse_gmail_message(
                raw,
                now=now,
                large_message_bytes=large_message_bytes,
                large_attachment_bytes=large_attachment_bytes,
            )
        except Exception as exc:
            errors.append(f"message {message_id}: {exc}")
    for event in events:
        if event["type"] == "delete":
            by_id.pop(event["id"], None)
        elif event["type"] == "labels" and event["id"] in by_id:
            message = by_id[event["id"]]
            labels = set(message.label_ids)
            labels.update(event.get("add") or [])
            for label in event.get("remove") or []:
                labels.discard(label)
            message.label_ids = sorted(labels)
            message.starred = "STARRED" in labels
            message.important = "IMPORTANT" in labels
            message.primary_category = exclusive_category(message.label_ids, message.subject)
            message.flags = [flag for flag in message.flags if flag not in {"unread", "read"}]
            message.flags.append("unread" if "UNREAD" in labels else "read")
    report = build_report(
        previous.account_email,
        list(by_id.values()),
        errors=errors,
        history_id=new_history,
        scanned_at=scanned_at,
        incremental=True,
    )
    return report
