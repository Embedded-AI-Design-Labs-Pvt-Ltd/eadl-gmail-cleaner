"""Desktop client for the EADL cloud API. GCP credentials are never used here."""

from __future__ import annotations

import httpx

from eadl_gmail_cleaner.archive.checksum import sha256_bytes
from eadl_gmail_cleaner.archive.transfer import ChunkUploader, complete_and_verify
from eadl_gmail_cleaner.errors import AdminConfigurationError, ConfirmationRequired, EadlError, SubscriptionRequired
from eadl_gmail_cleaner.security.redact import safe_http_error


class CloudApi:
    def __init__(self, api_base_url: str, session_token: str, transport: httpx.BaseTransport | None = None) -> None:
        if not api_base_url.startswith("https://") and not _local_dev(api_base_url):
            raise AdminConfigurationError("Cloud archive is unavailable because the EADL API is not configured for HTTPS.")
        if not session_token:
            raise AdminConfigurationError("Cloud archive is unavailable until Google sign-in returns an EADL session.")
        self.api_base_url = api_base_url.rstrip("/")
        self.session_token = session_token
        self.transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(transport=self.transport, timeout=60, headers={"Authorization": f"Bearer {self.session_token}"})

    def subscription(self) -> dict:
        return self._json("GET", "/v1/subscription")

    def quote(self) -> dict:
        return self._json("GET", "/v1/billing/quote")

    def checkout(self, *, quote_id: str, consent: bool) -> dict:
        if not consent:
            raise ConfirmationRequired("Payment stays cancelled until you accept the recurring charge.")
        return self._json("POST", "/v1/billing/checkout", {"quote_id": quote_id, "consent": True})

    def upload(self, *, filename: str, mime_type: str, data: bytes, message_id: str, confirmed: bool) -> dict:
        if not confirmed:
            raise ConfirmationRequired("Nothing is uploaded until you confirm this cloud archive.")
        digest = sha256_bytes(data)
        started = self._json(
            "POST",
            "/v1/archive/uploads",
            {
                "filename": filename,
                "mime_type": mime_type,
                "size_bytes": len(data),
                "sha256": digest,
                "message_id": message_id,
                "confirmed": True,
            },
        )
        upload_id = started["upload_id"]

        def put_chunk(offset: int, chunk: bytes) -> int:
            response = self._send(
                "PUT",
                f"/v1/archive/uploads/{upload_id}/chunks",
                content=chunk,
                headers={"Content-Range": f"bytes {offset}-{offset + len(chunk) - 1}/{len(data)}"},
            )
            body = response.json()
            return int(body["offset"])

        def current_offset() -> int:
            body = self._json("GET", f"/v1/archive/uploads/{upload_id}")
            return int(body.get("offset") or 0)

        ChunkUploader(put_chunk, current_offset).upload(data)
        finished = self._json("POST", f"/v1/archive/uploads/{upload_id}/complete", {})
        complete_and_verify(data, digest, finished["sha256"])
        return finished

    def archives(self) -> list[dict]:
        body = self._json("GET", "/v1/archive")
        return list(body.get("objects") or [])

    def _json(self, method: str, path: str, payload: dict | None = None) -> dict:
        response = self._send(method, path, json=payload)
        return response.json()

    def _send(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            with self._client() as client:
                response = client.request(method, f"{self.api_base_url}{path}", **kwargs)
        except httpx.HTTPError as exc:
            raise EadlError("Could not reach the EADL cloud service.") from exc
        if response.status_code == 402:
            raise SubscriptionRequired("New cloud uploads are paused until the subscription is active and has free space.")
        if response.status_code >= 400:
            raise EadlError(safe_http_error(response.text, response.status_code))
        return response


def _local_dev(url: str) -> bool:
    return url.startswith("http://127.0.0.1") or url.startswith("http://localhost")
