"""Adapter over the official Google API client.

Cleanup uses users.messages.trash. Permanent delete uses users.messages.delete
and is limited to messages the caller has already confirmed are in Trash.
"""

from __future__ import annotations

import base64
import re
import time

from eadl_gmail_cleaner.errors import MessageGone, NeedsReconnect
from eadl_gmail_cleaner.oauth.scopes import GMAIL_ACCESS_REQUIRED, PERMANENT_DELETE_REQUIRED
from eadl_gmail_cleaner.gmail.retry import QuotaPacer, RetryableError, with_retry

_RATE_LIMIT_MESSAGE = "Gmail is limiting how fast mail can be read. Wait a minute and scan again."
_DAILY_LIMIT_MESSAGE = "Gmail's daily read limit was reached. Scan again later."


def _error_text(exc: Exception) -> str:
    content = getattr(exc, "content", b"") or b""
    if isinstance(content, bytes):
        body = content.decode("utf-8", "replace")
    else:
        body = str(content)
    return f"{body} {exc}"


def translate_gmail_error(exc: Exception) -> Exception:
    """Turn a Google client error into a retry, a reconnect, or a short message."""
    if isinstance(exc, (RetryableError, MessageGone, NeedsReconnect)):
        return exc
    status = getattr(getattr(exc, "resp", None), "status", None)
    if status is None:
        status = getattr(exc, "status", None)
    text = _error_text(exc)
    compact = re.sub(r"[^a-z0-9]+", "", text.lower())
    if status == 403 and ("daily" in text.lower() or "perday" in compact):
        limited = Exception(_DAILY_LIMIT_MESSAGE)
        setattr(limited, "status", 403)
        return limited
    permission = status == 403 and any(
        marker in compact for marker in ("insufficient", "accessnotconfigured", "domainpolicy")
    )
    if permission:
        return NeedsReconnect(GMAIL_ACCESS_REQUIRED)
    rate_limited = status in (403, 429, 500, 503)
    if rate_limited:
        return RetryableError(int(status or 429), _RATE_LIMIT_MESSAGE)
    if status is not None:
        wrapped = Exception(f"Gmail API returned status {status}")
        setattr(wrapped, "status", int(status))
        return wrapped
    return exc


def raise_if_batch_failed(failures: list[Exception], found: int, requested: int) -> None:
    """Retry a batch that Gmail refused. Do not treat a refused batch as zero bytes."""
    if not failures:
        return
    translated = [translate_gmail_error(item) for item in failures]
    retryable = next((item for item in translated if isinstance(item, RetryableError)), None)
    if retryable is not None and found < requested:
        raise retryable
    if found == 0:
        raise translated[0]


class GoogleGmailService:
    def __init__(self, access_token: str, *, sleep=None) -> None:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        credentials = Credentials(token=access_token)
        self._gmail = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        self._drive = build("drive", "v3", credentials=credentials, cache_discovery=False)
        self._sleep = sleep or time.sleep
        # Stay well under the per-user ceiling. A batch of 50 gets at once is what makes Gmail return 403.
        self._pacer = QuotaPacer(units_per_second=80, sleep=self._sleep)

    def list_messages(self, query: str, page_token: str | None, max_results: int) -> dict:
        def call():
            self._pacer.wait(5)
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

        return with_retry(call, sleep=self._sleep, attempts=6)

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

        found: dict[str, dict] = {}

        def one_chunk(chunk: list[str]) -> None:
            self._pacer.wait(5 * len(chunk))
            batch = self._gmail.new_batch_http_request()
            failures: list[Exception] = []
            found_now: dict[str, dict] = {}

            def callback(request_id, response, exception):
                if exception is not None:
                    failures.append(exception)
                    return
                if not response:
                    return
                found_now[str(response.get("id") or request_id)] = response

            try:
                for message_id in chunk:
                    kwargs = {"userId": "me", "id": message_id, "format": message_format}
                    if message_format == "metadata" and metadata_headers:
                        kwargs["metadataHeaders"] = metadata_headers
                    batch.add(self._gmail.users().messages().get(**kwargs), callback=callback, request_id=message_id)
                batch.execute()
            except Exception as exc:
                raise self._translate(exc) from exc
            raise_if_batch_failed(failures, len(found_now), len(chunk))
            found.update(found_now)

        for start in range(0, len(ordered), 5):
            chunk = ordered[start : start + 5]
            with_retry(lambda chunk=chunk: one_chunk(chunk), sleep=self._sleep, attempts=8)
        return [found[message_id] for message_id in ordered if message_id in found]

    def get_raw_message(self, message_id: str) -> bytes:
        """The full message bytes, so a local copy can be restored as a mail file."""

        def call() -> bytes:
            self._pacer.wait(5)
            try:
                raw = self._gmail.users().messages().get(userId="me", id=message_id, format="raw").execute()
            except Exception as exc:
                raise self._translate(exc) from exc
            encoded = str(raw.get("raw") or "")
            if not encoded:
                return b""
            padded = encoded + "=" * (-len(encoded) % 4)
            return base64.urlsafe_b64decode(padded.encode("ascii"))

        return with_retry(call, sleep=self._sleep, attempts=8)

    def get_message(self, message_id: str) -> dict:
        def call():
            self._pacer.wait(5)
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
            self._pacer.wait(5)
            try:
                return self._gmail.users().messages().trash(userId="me", id=message_id).execute()
            except Exception as exc:
                raise self._translate(exc) from exc

        return with_retry(call, sleep=self._sleep)

    def batch_modify(self, message_ids: list[str], *, add_labels: list[str], remove_labels: list[str]) -> dict:
        """Apply label changes to many messages. Used to move a folder to Trash."""
        ids = [str(item) for item in message_ids if item]
        if not ids:
            return {}

        def call():
            try:
                result = {}
                for start in range(0, len(ids), 1000):
                    self._pacer.wait(50)
                    result = (
                        self._gmail.users()
                        .messages()
                        .batchModify(
                            userId="me",
                            body={
                                "ids": ids[start : start + 1000],
                                "addLabelIds": list(add_labels),
                                "removeLabelIds": list(remove_labels),
                            },
                        )
                        .execute()
                    )
            except Exception as exc:
                raise self._translate(exc) from exc
            return result if isinstance(result, dict) else {}

        return with_retry(call, sleep=self._sleep, attempts=6)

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
            self._pacer.wait(10)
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
                result = {}
                for start in range(0, len(ids), 1000):
                    self._pacer.wait(50)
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

    def user_labels(self) -> list[dict]:
        """Labels the account owner created. Listing them does not delete the label."""

        def call() -> list[dict]:
            self._pacer.wait(5)
            try:
                listed = self._gmail.users().labels().list(userId="me").execute()
            except Exception as exc:
                raise self._translate(exc) from exc
            wanted = []
            for item in listed.get("labels") or []:
                if str(item.get("type") or "") == "user" and item.get("id"):
                    wanted.append(str(item["id"]))
            found: dict[str, dict] = {}

            for start in range(0, len(wanted), 10):
                chunk = wanted[start : start + 10]
                failures: list[Exception] = []

                def chunk_callback(request_id, response, exception, failures=failures):
                    if exception is not None:
                        failures.append(exception)
                        return
                    if response:
                        found[str(request_id)] = response

                self._pacer.wait(len(chunk))
                batch = self._gmail.new_batch_http_request(callback=chunk_callback)
                for label_id in chunk:
                    batch.add(self._gmail.users().labels().get(userId="me", id=label_id), request_id=label_id)
                try:
                    batch.execute()
                except Exception as exc:
                    raise self._translate(exc) from exc
                raise_if_batch_failed(failures, len([item for item in chunk if item in found]), len(chunk))
            rows = []
            for label_id in wanted:
                detail = found.get(label_id) or {}
                detail["type"] = "user"
                detail["id"] = label_id
                rows.append(detail)
            return rows

        return with_retry(call, sleep=self._sleep, attempts=6)

    def label_counts(self) -> dict:
        """Mailbox size plus per-label message totals. No message bodies are downloaded."""

        def call():
            self._pacer.wait(5)
            try:
                listed = self._gmail.users().labels().list(userId="me").execute()
                profile = self._gmail.users().getProfile(userId="me").execute()
                label_ids = []
                user_names: dict[str, str] = {}
                for item in listed.get("labels") or []:
                    label_id = str(item.get("id") or "")
                    if label_id in {
                        "INBOX",
                        "SENT",
                        "DRAFT",
                        "TRASH",
                        "SPAM",
                        "UNREAD",
                        "STARRED",
                        "IMPORTANT",
                        "SCHEDULED",
                    } or label_id.startswith("CATEGORY_"):
                        label_ids.append(label_id)
                    elif str(item.get("type") or "") == "user" and label_id:
                        label_ids.append(label_id)
                        user_names[label_id] = str(item.get("name") or label_id)
                found: dict[str, dict] = {}
                failures: list[Exception] = []

                def callback(request_id, response, exception):
                    if exception is not None:
                        failures.append(exception)
                        return
                    if response:
                        found[str(request_id)] = response

                for start in range(0, len(label_ids), 10):
                    chunk = label_ids[start : start + 10]
                    failures.clear()
                    self._pacer.wait(len(chunk))
                    batch = self._gmail.new_batch_http_request(callback=callback)
                    for label_id in chunk:
                        batch.add(self._gmail.users().labels().get(userId="me", id=label_id), request_id=label_id)
                    batch.execute()
                    raise_if_batch_failed(failures, len([item for item in chunk if item in found]), len(chunk))
                for label_id, name in user_names.items():
                    detail = found.get(label_id)
                    if isinstance(detail, dict):
                        detail["type"] = detail.get("type") or "user"
                        detail["name"] = detail.get("name") or name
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
        translated = translate_gmail_error(exc)
        if isinstance(translated, RetryableError):
            return translated
        if status == 403:
            return NeedsReconnect(PERMANENT_DELETE_REQUIRED)
        return translated

    @staticmethod
    def _translate(exc: Exception) -> Exception:
        return translate_gmail_error(exc)
