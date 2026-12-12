"""Scan records. Each message is counted once in its exclusive category."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


EXCLUSIVE_CATEGORIES = (
    "trash",
    "spam",
    "purchases",
    "forums",
    "social",
    "updates",
    "promotions",
    "primary",
)

ORTHOGONAL_FILTERS = (
    "unread",
    "read",
    "old_1y",
    "old_2y",
    "old_3y",
    "old_5y",
    "large_message",
    "has_attachment",
    "large_attachment",
    "duplicate",
)

SUGGESTED_CLEANUP_CATEGORIES = frozenset({"spam", "promotions", "social", "forums"})


@dataclass
class CategoryStat:
    count: int = 0
    bytes: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MessageView:
    id: str
    thread_id: str
    history_id: str | None
    subject: str
    sender: str
    sender_email: str
    date: str | None
    size_bytes: int
    label_ids: list[str]
    snippet: str
    message_id_header: str | None
    attachments: list[dict]
    starred: bool
    important: bool
    primary_category: str = "primary"
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "MessageView":
        return cls(
            id=str(data["id"]),
            thread_id=str(data.get("thread_id") or ""),
            history_id=data.get("history_id"),
            subject=str(data.get("subject") or ""),
            sender=str(data.get("sender") or ""),
            sender_email=str(data.get("sender_email") or ""),
            date=data.get("date"),
            size_bytes=int(data.get("size_bytes") or 0),
            label_ids=list(data.get("label_ids") or []),
            snippet=str(data.get("snippet") or ""),
            message_id_header=data.get("message_id_header"),
            attachments=list(data.get("attachments") or []),
            starred=bool(data.get("starred")),
            important=bool(data.get("important")),
            primary_category=str(data.get("primary_category") or "primary"),
            flags=list(data.get("flags") or []),
        )


@dataclass
class ScanReport:
    account_email: str
    scanned: int
    total_bytes: int
    attachment_count: int
    categories: dict[str, CategoryStat]
    filters: dict[str, CategoryStat]
    potential_savings_bytes: int
    potential_savings_count: int
    trash_bytes: int
    errors: list[str]
    history_id: str | None
    scanned_at: str
    messages: list[MessageView]
    incremental: bool = False

    def to_dict(self) -> dict:
        return {
            "account_email": self.account_email,
            "scanned": self.scanned,
            "total_bytes": self.total_bytes,
            "attachment_count": self.attachment_count,
            "categories": {key: value.to_dict() for key, value in self.categories.items()},
            "filters": {key: value.to_dict() for key, value in self.filters.items()},
            "potential_savings_bytes": self.potential_savings_bytes,
            "potential_savings_count": self.potential_savings_count,
            "trash_bytes": self.trash_bytes,
            "errors": list(self.errors),
            "history_id": self.history_id,
            "scanned_at": self.scanned_at,
            "messages": [message.to_dict() for message in self.messages],
            "incremental": self.incremental,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ScanReport":
        return cls(
            account_email=str(data["account_email"]),
            scanned=int(data.get("scanned") or 0),
            total_bytes=int(data.get("total_bytes") or 0),
            attachment_count=int(data.get("attachment_count") or 0),
            categories={key: CategoryStat(**value) for key, value in (data.get("categories") or {}).items()},
            filters={key: CategoryStat(**value) for key, value in (data.get("filters") or {}).items()},
            potential_savings_bytes=int(data.get("potential_savings_bytes") or 0),
            potential_savings_count=int(data.get("potential_savings_count") or 0),
            trash_bytes=int(data.get("trash_bytes") or 0),
            errors=list(data.get("errors") or []),
            history_id=data.get("history_id"),
            scanned_at=str(data.get("scanned_at") or ""),
            messages=[MessageView.from_dict(item) for item in data.get("messages") or []],
            incremental=bool(data.get("incremental")),
        )
