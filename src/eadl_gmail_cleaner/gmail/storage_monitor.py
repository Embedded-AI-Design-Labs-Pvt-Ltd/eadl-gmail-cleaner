"""Google account storage figures.

Drive about.get supplies the Google account quota and Drive usage.
Gmail and Photos breakdowns are not provided by that API and stay unavailable.
Moving mail into EADL cloud storage does not increase the Google account quota.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

GOOGLE_ONE_PLANS_URL = "https://one.google.com/about/plans"

GMAIL_UNAVAILABLE = (
    "Gmail does not publish a separate mailbox quota on the Google API used here. "
    "This figure is unavailable."
)
PHOTOS_UNAVAILABLE = (
    "Google Photos does not provide a supported separate usage field on this API. "
    "This figure is unavailable."
)
QUOTA_NOTE = (
    "Google account storage and EADL cloud archive storage are separate. "
    "Uploading a copy to EADL does not increase your Google One quota."
)


@dataclass
class StorageSnapshot:
    total_limit_bytes: int | None
    total_used_bytes: int | None
    drive_used_bytes: int | None
    drive_trash_bytes: int | None
    gmail_used_bytes: int | None
    photos_used_bytes: int | None
    unavailable: dict[str, str] = field(default_factory=dict)
    usage_percent: float | None = None
    plans_url: str = GOOGLE_ONE_PLANS_URL
    quota_note: str = QUOTA_NOTE

    def to_dict(self) -> dict:
        return asdict(self)


def _parse_quota_number(quota: dict, key: str) -> int | None:
    if key not in quota or quota[key] in (None, ""):
        return None
    try:
        return int(quota[key])
    except (TypeError, ValueError):
        return None


def snapshot_from_drive_about(about: dict | None) -> StorageSnapshot:
    quota = {}
    if isinstance(about, dict):
        quota = about.get("storageQuota") or {}
        if not isinstance(quota, dict):
            quota = {}
    limit_bytes = _parse_quota_number(quota, "limit")
    used_bytes = _parse_quota_number(quota, "usage")
    drive_bytes = _parse_quota_number(quota, "usageInDrive")
    trash_bytes = _parse_quota_number(quota, "usageInDriveTrash")
    percent = None
    if limit_bytes and used_bytes is not None and limit_bytes > 0:
        percent = round((used_bytes / limit_bytes) * 100, 1)
    unavailable = {"gmail": GMAIL_UNAVAILABLE, "photos": PHOTOS_UNAVAILABLE}
    if used_bytes is None or limit_bytes is None:
        unavailable["total"] = "Google account storage was not returned by the Drive about API."
    if drive_bytes is None:
        unavailable["drive"] = "Google Drive usage was not returned by the Drive about API."
    return StorageSnapshot(
        total_limit_bytes=limit_bytes,
        total_used_bytes=used_bytes,
        drive_used_bytes=drive_bytes,
        drive_trash_bytes=trash_bytes,
        gmail_used_bytes=None,
        photos_used_bytes=None,
        unavailable=unavailable,
        usage_percent=percent,
    )


@dataclass
class ThresholdNotice:
    triggered: bool
    unknown: bool
    threshold_bytes: int
    reasons: list[str]

    def to_dict(self) -> dict:
        return asdict(self)


def threshold_notice(
    *,
    measured_gmail_bytes: int | None,
    quota_used_bytes: int | None,
    threshold_bytes: int,
) -> ThresholdNotice:
    reasons: list[str] = []
    if measured_gmail_bytes is not None and measured_gmail_bytes > threshold_bytes:
        reasons.append("The sum of Gmail sizeEstimate values from the scan is above the archive threshold.")
    if quota_used_bytes is not None and quota_used_bytes > threshold_bytes:
        reasons.append("Google account storage reported by Drive is above the archive threshold.")
    if measured_gmail_bytes is None and quota_used_bytes is None:
        return ThresholdNotice(False, True, threshold_bytes, ["Storage usage is unavailable, so the threshold was not applied."])
    return ThresholdNotice(bool(reasons), False, threshold_bytes, reasons)
