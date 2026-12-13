"""Folder size totals. Large folders are scaled from a spread sample so Gmail is not asked for every message."""

from __future__ import annotations

# At or below this count, every message size is read. Above it, a spread sample is scaled.
FOLDER_EXACT_LIMIT = 200


def spread_sample(ids: list[str], limit: int) -> list[str]:
    """Pick ids from the start, middle, and end of the folder."""
    unique: list[str] = []
    seen: set[str] = set()
    for item in ids:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    if limit <= 0 or len(unique) <= limit:
        return unique
    if limit == 1:
        return [unique[0]]
    step = (len(unique) - 1) / (limit - 1)
    picked: list[str] = []
    picked_set: set[str] = set()
    for index in range(limit):
        choice = unique[round(index * step)]
        if choice not in picked_set:
            picked_set.add(choice)
            picked.append(choice)
    return picked


def scale_measured_bytes(measured: int, sample_count: int, total_count: int) -> tuple[int, bool]:
    """Return (bytes, estimated). Estimated is true when the total is scaled from a sample."""
    if total_count <= 0 or sample_count <= 0:
        return 0, False
    if sample_count >= total_count:
        return int(measured), False
    return int(measured * total_count / sample_count), True
