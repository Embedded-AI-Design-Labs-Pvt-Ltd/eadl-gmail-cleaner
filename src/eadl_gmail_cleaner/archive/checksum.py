"""SHA-256 helpers and compression decisions."""

from __future__ import annotations

import gzip
import hashlib
import io

from eadl_gmail_cleaner.errors import ChecksumMismatch

ALREADY_COMPRESSED = {
    ".zip", ".rar", ".7z", ".gz", ".tgz", ".mp4", ".mov", ".avi", ".mkv",
    ".mpeg", ".mpg", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp3", ".pdf",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_sha256(data: bytes, expected: str) -> str:
    actual = sha256_bytes(data)
    if actual.lower() != expected.lower():
        raise ChecksumMismatch("The archive checksum does not match the original attachment.")
    return actual


def should_compress(data: bytes, filename: str) -> bool:
    suffix = ""
    lower = filename.lower()
    for candidate in ALREADY_COMPRESSED:
        if lower.endswith(candidate):
            return False
    if len(data) < 256:
        return False
    compressed = gzip.compress(data, compresslevel=6)
    return len(compressed) < int(len(data) * 0.95)


def maybe_compress(data: bytes, filename: str) -> tuple[bytes, bool]:
    if not should_compress(data, filename):
        return data, False
    return gzip.compress(data, compresslevel=6), True


def maybe_decompress(data: bytes, compressed: bool) -> bytes:
    if not compressed:
        return data
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as handle:
        return handle.read()
