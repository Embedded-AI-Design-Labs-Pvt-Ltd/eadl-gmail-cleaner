"""Adapter over the official Google API client.

Cleanup uses users.messages.trash. Permanent delete uses users.messages.delete
and is limited to messages the caller has already confirmed are in Trash.
"""

from __future__ import annotations

from eadl_gmail_cleaner.errors import MessageGone, NeedsReconnect
from eadl_gmail_cleaner.oauth.scopes import PERMANENT_DELETE_REQUIRED
from eadl_gmail_cleaner.gmail.retry import RetryableError, with_retry


class GoogleGmailService:
    def __init__(self, access_token: str, *, sleep=None) -> None:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        credentials = Credentials(token=access_token)
        self._gmail = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        self._drive = build("drive", "v3", credentials=credentials, cache_discovery=False)
        self._sleep = sleep

    def list_messages(self, query: str, page_token: str | None, max_results: int) -> dict:
        def call():
            try:
                request = self._gmail.users().messages().list(
                    userId="me",
                    q=query,
                    pageToken=page_token,
                    maxResults=max_results,
                )
                return request.execute()
            except Exception as exc:
                raise self._translate(exc) from exc

        return with_retry(call, sleep=self._sleep)

    def get_messages(
        self,
        message_ids: list[str],
        *,
        message_format: str = "metadata",
        metadata_headers: list[str] | None = None,
    ) -> list[dict]:
        """Fetch many messages in batches. Metadata requests do not download bodies."""
        ordered = [str(item) for item in message_ids if item]
        if not ordered:
            return []

        def call():
            found: dict[str, dict] = {}
            try:
                for start in range(0, len(ordered), 50):
                    chunk = ordered[start : start + 50]
                    batch = self._gmail.new_batch_http_request()

                    def callback(request_id, response, exception):
                        if exception is not None or not response:
                            return
                        found[str(response.get("id") or request_id)] = response

                    for message_id in chunk:
                        kwargs = {"userId": "me", "id": message_id, "format": message_format}
                        if message_format == "metadata" and metadata_headers:
                            kwargs["metadataHeaders"] = metadata_headers
                        batch.add(self._gmail.users().messages().get(**kwargs), callback=callback, request_id=message_id)
                    batch.execute()
            except Exception as exc:
                raise self._translate(exc) from exc
            return [found[message_id] for message_id in ordered if message_id in found]

        return with_retry(call, sleep=self._sleep)

    def get_message(self, message_id: str) -> dict:
        def call():
            try:
                return (
                    self._gmail.users()
                    .messages()
                    .get(
                        userId="me",
                        id=message_id,
                        format="full",
                    )
                    .execute()
                )
            except Exception as exc:
                raise self._translate(exc) from exc

        return with_retry(call, sleep=self._sleep)

    def get_attachment(self, message_id: str, attachment_id: str) -> dict:
        def call():
            try:
                return (
                    self._gmail.users()
                    .messages()
                    .attachments()
                    .get(userId="me", messageId=message_id, id=attachment_id)
                    .execute()
                )
            except Exception as exc:
                raise self._translate(exc) from exc

        return with_retry(call, sleep=self._sleep)

    def trash_message(self, message_id: str) -> dict:
        def call():
            try:
                return self._gmail.users().messages().trash(userId="me", id=message_id).execute()
            except Exception as exc:
                raise self._translate(exc) from exc

        return with_retry(call, sleep=self._sleep)

    def message_labels(self, message_id: str) -> dict:
        """Read the current id and labels. A 404 means Gmail has already removed the message."""

        def call():
            try:
                raw = (
                    self._gmail.users()
                    .messages()
                    .get(userId="me", id=message_id, format="minimal")
                    .execute()
                )
            except Exception as exc:
                raise self._missing_or_translate(exc) from exc
            return {"id": str(raw.get("id") or message_id), "label_ids": list(raw.get("labelIds") or [])}

        return with_retry(call, sleep=self._sleep)

    def delete_message(self, message_id: str) -> dict:
        """Permanently delete one message, including its attachments. It does not go to Trash."""

        def call():
            try:
                result = self._gmail.users().messages().delete(userId="me", id=message_id).execute()
            except Exception as exc:
                raise self._missing_or_translate(exc) from exc
            return result if isinstance(result, dict) else {}

        return with_retry(call, sleep=self._sleep)

    def batch_delete(self, message_ids: list[str]) -> dict:
        """Permanently delete many messages. Gmail does not move them to Trash."""
        ids = [str(item) for item in message_ids if item]
        if not ids:
            return {}

        def call():
            try:
                for start in range(0, len(ids), 1000):
                    result = (
                        self._gmail.users()
                        .messages()
                        .batchDelete(userId="me", body={"ids": ids[start : start + 1000]})
                        .execute()
                    )
            except Exception as exc:
                raise self._missing_or_translate(exc) from exc
            return result if isinstance(result, dict) else {}

        return with_retry(call, sleep=self._sleep)

    def untrash_message(self, message_id: str) -> dict:
        def call():
            try:
                return self._gmail.users().messages().untrash(userId="me", id=message_id).execute()
            except Exception as exc:
                raise self._translate(exc) from exc

        return with_retry(call, sleep=self._sleep)

    def label_counts(self) -> dict:
        """Mailbox size plus per-label message totals. No message bodies are downloaded."""

        def call():
            try:
                listed = self._gmail.users().labels().list(userId="me").execute()
                profile = self._gmail.users().getProfile(userId="me").execute()
                label_ids = []
                for item in listed.get("labels") or []:
                    label_id = str(item.get("id") or "")
                    if label_id in {"INBOX", "TRASH", "SPAM", "UNREAD", "STARRED", "IMPORTANT"} or label_id.startswith("CATEGORY_"):
                        label_ids.append(label_id)
                found: dict[str, dict] = {}

                def callback(request_id, response, exception):
                    if exception is None and response:
                        found[str(request_id)] = response

                if label_ids:
                    batch = self._gmail.new_batch_http_request(callback=callback)
                    for label_id in label_ids:
                        batch.add(self._gmail.users().labels().get(userId="me", id=label_id), request_id=label_id)
                    batch.execute()
                return {"profile": profile, "labels": found}
            except Exception as exc:
                raise self._translate(exc) from exc

        return with_retry(call, sleep=self._sleep)

    def get_profile(self) -> dict:
        def call():
            try:
                return self._gmail.users().getProfile(userId="me").execute()
            except Exception as exc:
                raise self._translate(exc) from exc

        return with_retry(call, sleep=self._sleep)

    def history_list(self, start_history_id: str, page_token: str | None) -> dict:
        def call():
            try:
                kwargs = {"userId": "me", "startHistoryId": start_history_id}
                if page_token:
                    kwargs["pageToken"] = page_token
                return self._gmail.users().history().list(**kwargs).execute()
            except Exception as exc:
                raise self._translate(exc) from exc

        return with_retry(call, sleep=self._sleep)

    def about_storage(self) -> dict:
        def call():
            try:
                return self._drive.about().get(fields="storageQuota").execute()
            except Exception as exc:
                raise self._translate(exc) from exc

        return with_retry(call, sleep=self._sleep)

    @staticmethod
    def _missing_or_translate(exc: Exception) -> Exception:
        status = getattr(getattr(exc, "resp", None), "status", None)
        if status == 404:
            return MessageGone("That message is already gone from Gmail.")
        if status == 403:
            return NeedsReconnect(PERMANENT_DELETE_REQUIRED)
        return GoogleGmailService._translate(exc)

    @staticmethod
    def _translate(exc: Exception) -> Exception:
        status = getattr(getattr(exc, "resp", None), "status", None)
        if status in (429, 500, 503):
            return RetryableError(int(status), str(exc))
        if status is not None:
            wrapped = Exception(f"Gmail API returned status {status}")
            setattr(wrapped, "status", int(status))
            return wrapped
        return exc
