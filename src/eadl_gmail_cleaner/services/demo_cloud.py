"""Local demo trial used when no EADL cloud API address is configured.

Files stay on this computer. The trial does not charge a card or call a payment provider.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from eadl_gmail_cleaner.archive.checksum import sha256_bytes
from eadl_gmail_cleaner.errors import ConfirmationRequired, SubscriptionRequired
from eadl_gmail_cleaner.security.permissions import restrict_to_user

TRIAL_BYTES = 1_000_000_000


class DemoCloud:
    def __init__(self, account_dir: Path) -> None:
        self.root = account_dir / "demo_cloud"
        self.files = self.root / "files"
        self.manifest_path = self.root / "manifest.json"
        restrict_to_user(account_dir)
        self.files.mkdir(parents=True, exist_ok=True)
        self.objects = self._load()

    def _load(self) -> list[dict]:
        if not self.manifest_path.exists():
            return []
        data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        return list(data.get("objects") or [])

    def _save(self) -> None:
        self.manifest_path.write_text(json.dumps({"objects": self.objects}, indent=2), encoding="utf-8")

    def _used(self) -> int:
        return sum(int(item.get("size_bytes") or 0) for item in self.objects)

    def subscription(self) -> dict:
        used = self._used()
        return {
            "available": True,
            "plan_name": "Demo trial",
            "allocated_bytes": TRIAL_BYTES,
            "used_bytes": used,
            "remaining_bytes": max(TRIAL_BYTES - used, 0),
            "amount": "0.00",
            "currency": "USD",
            "billing_period": "trial",
            "renewal_at": None,
            "payment_status": "demo",
            "status": "trial",
            "detail": "Demo trial on this computer. No card is charged, and the files stay on this device.",
        }

    def quote(self) -> dict:
        return {
            "quote_id": "demo-trial",
            "plan_name": "Demo trial",
            "total": "0.00",
            "currency": "USD",
            "billing_period": "trial",
            "storage_gb": "1",
            "period_days": 14,
            "additional_storage_price": "0.00",
            "consent_text": "This demo trial stores archives on this computer. Nothing is charged.",
        }

    def checkout(self, *, quote_id: str, consent: bool) -> dict:
        if not consent:
            raise ConfirmationRequired("The demo trial stays inactive until you accept it.")
        return {
            "status": "trial",
            "mode": "demo",
            "quote_id": quote_id,
            "detail": "Demo trial is active. No payment was taken.",
        }

    def archives(self) -> list[dict]:
        return [dict(item) for item in self.objects]

    def upload(self, *, filename: str, mime_type: str, data: bytes, message_id: str, confirmed: bool) -> dict:
        if not confirmed:
            raise ConfirmationRequired("Nothing is stored in the demo trial until you confirm it.")
        if self._used() + len(data) > TRIAL_BYTES:
            raise SubscriptionRequired("This file is larger than the remaining demo trial space.")
        digest = sha256_bytes(data)
        object_id = uuid.uuid4().hex
        target = self.files / f"{object_id}.bin"
        target.write_bytes(data)
        record = {
            "id": object_id,
            "filename": filename,
            "mime_type": mime_type,
            "size_bytes": len(data),
            "sha256": digest,
            "message_id": message_id,
            "verified": True,
        }
        self.objects.append(record)
        self._save()
        return record
