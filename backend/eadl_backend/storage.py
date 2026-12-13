"""Object storage. The memory driver is for tests. GCS uses Application Default Credentials."""

from __future__ import annotations

import hashlib
import os


class MemoryStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytearray] = {}

    def start(self, object_name: str) -> None:
        self.objects[object_name] = bytearray()

    def write(self, object_name: str, offset: int, data: bytes) -> int:
        buf = self.objects[object_name]
        if offset != len(buf):
            raise ValueError("Upload offset does not match the bytes already stored. Resume from the saved offset.")
        buf.extend(data)
        return len(buf)

    def offset(self, object_name: str) -> int:
        return len(self.objects.get(object_name, b""))

    def finish(self, object_name: str, expected_sha256: str) -> str:
        actual = hashlib.sha256(bytes(self.objects[object_name])).hexdigest()
        if actual != expected_sha256:
            raise ValueError("Stored object checksum does not match.")
        return actual

    def read(self, object_name: str) -> bytes:
        return bytes(self.objects[object_name])

    def delete(self, object_name: str) -> None:
        self.objects.pop(object_name, None)

    def exists(self, object_name: str) -> bool:
        return object_name in self.objects


class GoogleCloudStorage:
    """Private bucket access using the runtime service identity. No key file is read."""

    def __init__(self, bucket_name: str) -> None:
        from google.cloud import storage

        self._bucket = storage.Client().bucket(bucket_name)
        self._memory = MemoryStorage()

    def start(self, object_name: str) -> None:
        self._memory.start(object_name)

    def write(self, object_name: str, offset: int, data: bytes) -> int:
        return self._memory.write(object_name, offset, data)

    def offset(self, object_name: str) -> int:
        return self._memory.offset(object_name)

    def finish(self, object_name: str, expected_sha256: str) -> str:
        digest = self._memory.finish(object_name, expected_sha256)
        blob = self._bucket.blob(object_name)
        blob.upload_from_string(self._memory.read(object_name))
        blob.reload()
        if blob.size != len(self._memory.read(object_name)):
            raise ValueError("Cloud object size does not match the upload.")
        return digest

    def read(self, object_name: str) -> bytes:
        return self._bucket.blob(object_name).download_as_bytes()

    def delete(self, object_name: str) -> None:
        self._bucket.blob(object_name).delete()
        self._memory.delete(object_name)

    def exists(self, object_name: str) -> bool:
        return self._bucket.blob(object_name).exists()


def open_storage():
    """Use the private bucket when an administrator set it. Otherwise keep uploads in memory."""
    bucket = os.environ.get("EADL_GCS_BUCKET", "").strip()
    if not bucket:
        return MemoryStorage(), "memory"
    return GoogleCloudStorage(bucket), "gcs"
