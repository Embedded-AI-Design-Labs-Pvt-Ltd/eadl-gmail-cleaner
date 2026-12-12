"""Chunked upload with resume. Used by tests and by the desktop cloud client."""

from __future__ import annotations

from collections.abc import Callable

from eadl_gmail_cleaner.archive.checksum import sha256_bytes
from eadl_gmail_cleaner.errors import ChecksumMismatch


class UploadRejected(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class ChunkUploader:
    def __init__(self, put_chunk: Callable[[int, bytes], int], current_offset: Callable[[], int], chunk_size: int = 1024 * 256) -> None:
        self.put_chunk = put_chunk
        self.current_offset = current_offset
        self.chunk_size = chunk_size
        self.offset = 0

    def upload(self, data: bytes) -> int:
        self.offset = self.current_offset()
        while self.offset < len(data):
            chunk = data[self.offset : self.offset + self.chunk_size]
            self.offset = self.put_chunk(self.offset, chunk)
        return self.offset

    def resume(self, data: bytes) -> int:
        self.offset = self.current_offset()
        return self.upload(data)


def complete_and_verify(data: bytes, expected_sha256: str, remote_sha256: str) -> str:
    local = sha256_bytes(data)
    if local != expected_sha256 or remote_sha256 != expected_sha256:
        raise ChecksumMismatch("Cloud storage did not return a matching SHA-256 checksum.")
    return remote_sha256
