"""Per-account local archive. Files are checksum-verified before they are marked ready."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from eadl_gmail_cleaner.archive.checksum import maybe_compress, maybe_decompress, sha256_bytes, verify_sha256
from eadl_gmail_cleaner.errors import AlreadyRestored, ChecksumMismatch, ConfirmationRequired, IsolationError
from eadl_gmail_cleaner.security.permissions import restrict_to_user


def safe_filename(name: str) -> str:
    cleaned = Path(name or "").name
    allowed = []
    for char in cleaned:
        if char.isalnum() or char in "._ -":
            allowed.append(char)
        else:
            allowed.append("_")
    result = "".join(allowed).strip(" .")
    if not result or result in {".", ".."}:
        result = "attachment"
    return result[:180]


class LocalArchive:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.manifest_path = root / "manifest.json"
        self.files = root / "files"
        restrict_to_user(root)
        self.files.mkdir(parents=True, exist_ok=True)
        self.entries: list[dict] = []
        self._load()

    def _load(self) -> None:
        if not self.manifest_path.exists():
            self.entries = []
            return
        data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.entries = list(data.get("entries") or [])

    def save(self) -> None:
        payload = {"entries": self.entries}
        self.manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def store(
        self,
        *,
        account_email: str,
        message_id: str,
        thread_id: str,
        subject: str,
        sender: str,
        date: str | None,
        filename: str,
        mime_type: str,
        data: bytes,
        confirmed: bool,
    ) -> dict:
        if not confirmed:
            raise ConfirmationRequired("Nothing is archived until you confirm this archive.")
        if not data:
            raise ValueError("The attachment was empty, so it was not archived.")
        digest = sha256_bytes(data)
        stored, compressed = maybe_compress(data, filename)
        archive_id = uuid.uuid4().hex
        target = self.files / f"{archive_id}.bin"
        target.write_bytes(stored)
        reread = target.read_bytes()
        if reread != stored:
            target.unlink(missing_ok=True)
            raise ChecksumMismatch("The local archive file could not be read back.")
        original = maybe_decompress(reread, compressed)
        verify_sha256(original, digest)
        entry = {
            "id": archive_id,
            "account_email": account_email,
            "message_id": message_id,
            "thread_id": thread_id,
            "subject": subject,
            "sender": sender,
            "date": date,
            "original_filename": Path(filename).name,
            "mime_type": mime_type,
            "sha256": digest,
            "original_size": len(data),
            "stored_size": len(stored),
            "compressed": compressed,
            "verified": True,
            "restored": False,
            "restore_count": 0,
            "storage": "local",
        }
        self.entries.append(entry)
        self.save()
        return entry

    def list_entries(self, account_email: str) -> list[dict]:
        return [dict(item) for item in self.entries if item.get("account_email") == account_email]

    def total_bytes(self, account_email: str) -> int:
        return sum(int(item.get("stored_size") or 0) for item in self.list_entries(account_email))

    def verified_message_ids(self, account_email: str) -> set[str]:
        return {
            item["message_id"]
            for item in self.entries
            if item.get("account_email") == account_email and item.get("verified")
        }

    def get(self, account_email: str, archive_id: str) -> dict:
        for item in self.entries:
            if item.get("id") == archive_id and item.get("account_email") == account_email:
                return item
        raise IsolationError("That archive belongs to a different account or does not exist.")

    def restore(self, account_email: str, archive_id: str, dest_dir: Path, *, allow_repeat: bool = False) -> dict:
        entry = self.get(account_email, archive_id)
        if entry.get("restored") and not allow_repeat:
            raise AlreadyRestored(
                f"{entry['original_filename']} was already restored. Restore it again only if you still need another copy."
            )
        blob = (self.files / f"{archive_id}.bin").read_bytes()
        data = maybe_decompress(blob, bool(entry.get("compressed")))
        verify_sha256(data, entry["sha256"])
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / safe_filename(entry["original_filename"])
        if target.exists() and not allow_repeat:
            raise AlreadyRestored("A restored file with this name is already in the destination folder.")
        target.write_bytes(data)
        entry["restored"] = True
        entry["restore_count"] = int(entry.get("restore_count") or 0) + 1
        entry["last_restore_path"] = str(target)
        self.save()
        return {"path": str(target), "sha256": entry["sha256"], "archive_id": archive_id}
