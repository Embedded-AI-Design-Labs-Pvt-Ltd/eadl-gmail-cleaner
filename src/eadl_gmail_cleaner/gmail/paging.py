"""Gmail list pagination. The caller supplies one page at a time."""

from __future__ import annotations

from collections.abc import Callable

PageFn = Callable[[str, str | None, int], dict]

FULL_SCAN_QUERY = "in:anywhere OR in:spam OR in:trash"


def collect_message_ids(
    list_page: PageFn,
    *,
    query: str = FULL_SCAN_QUERY,
    max_results: int = 100,
    limit: int | None = None,
    on_page: Callable[[int, str | None], None] | None = None,
) -> list[str]:
    ids: list[str] = []
    token: str | None = None
    page_number = 0
    while True:
        page = list_page(query, token, max_results)
        page_number += 1
        for item in page.get("messages") or []:
            message_id = item.get("id")
            if message_id:
                ids.append(str(message_id))
            if limit is not None and len(ids) >= limit:
                if on_page:
                    on_page(page_number, page.get("nextPageToken") or None)
                return ids[:limit]
        token = page.get("nextPageToken") or None
        if on_page:
            on_page(page_number, token)
        if not token:
            return ids


def parse_history_page(page: dict) -> tuple[list[dict], str | None]:
    """Turn a history.list response into add/delete/label events."""
    events: list[dict] = []
    for record in page.get("history") or []:
        for added in record.get("messagesAdded") or []:
            message = added.get("message") or {}
            if message.get("id"):
                events.append({"type": "add", "id": message["id"]})
        for deleted in record.get("messagesDeleted") or []:
            message = deleted.get("message") or {}
            if message.get("id"):
                events.append({"type": "delete", "id": message["id"]})
        for change in record.get("labelsAdded") or []:
            message = change.get("message") or {}
            if message.get("id"):
                events.append({"type": "labels", "id": message["id"], "add": list(change.get("labelIds") or []), "remove": []})
        for change in record.get("labelsRemoved") or []:
            message = change.get("message") or {}
            if message.get("id"):
                events.append({"type": "labels", "id": message["id"], "add": [], "remove": list(change.get("labelIds") or [])})
    return events, page.get("nextPageToken") or None
