"""Desktop application controller. The UI calls this; it does not invent cloud results."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from eadl_gmail_cleaner.accounts.manager import MAX_ACCOUNTS, Account, AccountManager, normalize_email
from eadl_gmail_cleaner.accounts.owner import load_owner, save_owner
from eadl_gmail_cleaner.billing.google_offer import offer_for_quota
from eadl_gmail_cleaner.archive.checksum import maybe_decompress
from eadl_gmail_cleaner.archive.local_store import LocalArchive
from eadl_gmail_cleaner.config.paths import account_storage_dir, ensure_dir
from eadl_gmail_cleaner.config.settings import (
    UserSettings,
    evaluate_startup,
    load_user_settings,
    save_user_settings,
)
from eadl_gmail_cleaner.errors import ConfirmationRequired, IsolationError, MessageGone, NeedsReconnect
from eadl_gmail_cleaner.gmail.attachments import attachment_search_query, estimate_cloud_bytes, matching_attachments
from eadl_gmail_cleaner.gmail.classifier import overview_from_labels
from eadl_gmail_cleaner.gmail.cleanup import execute_permanent_delete, execute_trash, preview_cleanup, preview_permanent_delete
from eadl_gmail_cleaner.gmail.models import ScanReport
from eadl_gmail_cleaner.gmail.paging import collect_message_ids
from eadl_gmail_cleaner.gmail import sizes as folder_sizes
from eadl_gmail_cleaner.gmail.parse import decode_attachment_data, parse_gmail_message
from eadl_gmail_cleaner.gmail.scanner import scan_mailbox
from eadl_gmail_cleaner.gmail.storage_monitor import snapshot_from_drive_about, threshold_notice
from eadl_gmail_cleaner.oauth.flow import (
    LoopbackServer,
    build_authorization_url,
    exchange_code,
    open_browser,
    refresh_tokens,
)
from eadl_gmail_cleaner.oauth.pkce import generate_pkce, generate_state
from eadl_gmail_cleaner.oauth.scopes import (
    GMAIL_ACCESS_REQUIRED,
    PERMANENT_DELETE_REQUIRED,
    has_gmail_modify,
    has_permanent_delete,
    scopes_for,
)
from eadl_gmail_cleaner.security.token_store import KeyringTokenStore, MemoryTokenStore
from eadl_gmail_cleaner.services.activity import ActivityLog
from eadl_gmail_cleaner.services.cloud_api import CloudApi
from eadl_gmail_cleaner.services.demo_cloud import DemoCloud

FOLDER_QUERIES = {
    "unread": "is:unread -in:trash -is:starred -is:important",
    "read": "-is:unread -in:trash -is:starred -is:important",
    "updates": "category:updates -in:trash -is:starred -is:important",
    "trash": "in:trash",
    "purchases": "category:purchases -in:trash -is:starred -is:important",
    "promotions": "category:promotions -in:trash -is:starred -is:important",
    "forums": "category:forums -in:trash -is:starred -is:important",
    "social": "category:social -in:trash -is:starred -is:important",
    "inbox": "in:inbox -is:starred -is:important",
}

# These folders sit in the inbox. Removing one reduces the inbox size.
INBOX_PARTS = ("updates", "promotions", "purchases", "social", "forums")
SCAN_FOLDERS = ("unread", "read", "updates", "promotions", "purchases", "inbox")

RESTORE_LIMITATION = (
    "Gmail does not let a third-party app put a message back with its original message id. "
    "Labels and thread placement can differ after a restore. "
    "Attachment restore writes the verified file to a folder you choose. "
    "Putting the original message back into Gmail requires the separate gmail.insert permission, "
    "which is requested only if you choose email restore. The default sign-in does not include it."
)


def _size_failure(exc: Exception) -> str:
    text = str(exc)
    lowered = text.lower()
    if "403" in text or "limit" in lowered or "rate" in lowered:
        return "Gmail limited this read. Scan again."
    return "Size was not returned. Scan again."


class Controller:
    def __init__(
        self,
        root: Path,
        *,
        token_store=None,
        gmail_factory=None,
        package_dir: Path | None = None,
        scan_root: Path | None = None,
        transport=None,
        opener=None,
        clock=None,
    ) -> None:
        self.root = ensure_dir(root)
        self.package_dir = package_dir
        self.scan_root = scan_root
        self.transport = transport
        self.opener = opener
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.tokens = token_store if token_store is not None else KeyringTokenStore()
        self.gmail_factory = gmail_factory
        self.accounts = AccountManager(self.root / "accounts.json")
        self._owner_path = self.root / "owner.json"
        self.settings = load_user_settings(self.root / "settings.json")
        self.activity = ActivityLog(self.root / "activity.jsonl")
        self.last_automatic: dict | None = None
        self._listed_messages: dict[str, dict[str, dict]] = {}
        self._deeper_page: dict[str, str | None] = {}
        self._state_page: dict[str, dict[str, str | None]] = {}
        self._folder_plan: dict[tuple[str, str], dict] = {}
        self._large_message_cache: dict[str, list[dict]] = {}
        self._attachment_cache: dict[str, dict] = {}
        self._startup = evaluate_startup(package_dir, scan_root=scan_root if scan_root is not None else package_dir)

    def now(self) -> datetime:
        return self.clock()

    def startup_status(self):
        self._startup = evaluate_startup(self.package_dir, scan_root=self.scan_root if self.scan_root is not None else self.package_dir)
        return self._startup

    def privacy_accepted(self) -> bool:
        return bool(self.settings.privacy_accepted_at)

    def owner_profile(self) -> dict | None:
        return load_owner(self._owner_path)

    def save_owner_profile(self, date_of_birth: str, mobile: str) -> dict:
        profile = save_owner(self._owner_path, date_of_birth, mobile, today=self.now().date())
        self.activity.write("owner_profile_saved", "The date of birth and mobile number were saved on this computer.")
        return {"saved": True, "date_of_birth": profile["date_of_birth"]}

    def accept_privacy(self) -> None:
        self.settings.privacy_accepted_at = self.now().isoformat()
        self._save_settings()
        self.activity.write("privacy_accepted", "The privacy notice was accepted.")

    def settings_view(self) -> dict:
        return self.settings.to_dict()

    def update_settings(self, **changes) -> dict:
        data = self.settings.to_dict()
        data.update(changes)
        self.settings = UserSettings.from_dict(data)
        self._save_settings()
        self.activity.write("settings_updated", "Settings were updated.")
        return self.settings.to_dict()

    def _save_settings(self) -> None:
        if self.accounts.active_email:
            self.settings.active_email = self.accounts.active_email
        save_user_settings(self.root / "settings.json", self.settings)

    def list_accounts(self) -> list[dict]:
        return [account.to_dict() for account in self.accounts.list_accounts()]

    def active_account(self) -> dict | None:
        if not self.accounts.active_email:
            return None
        return self.accounts.get(self.accounts.active_email).to_dict()

    def switch_account(self, email: str) -> dict:
        account = self.accounts.switch(email)
        self._save_settings()
        self.activity.write("account_switched", "The active mailbox changed.", account=account.email)
        return account.to_dict()

    def remove_account(self, email: str) -> None:
        key = self.accounts.remove(email)
        self.tokens.delete(key)
        self.activity.write("account_removed", "The account and its saved sign-in token were removed from this device.", account=key)
        self._save_settings()

    def connect_google(self, email: str = "", purpose: str = "connect", timeout: float = 180) -> dict:
        status = self.startup_status()
        status.raise_if_blocked()
        hint = normalize_email(email) if str(email or "").strip() else ""
        verifier, challenge = generate_pkce()
        state = generate_state()
        scopes = scopes_for(purpose)
        server = LoopbackServer(state)
        server.start()
        try:
            url = build_authorization_url(
                client_id=status.oauth_client_id,
                redirect_uri=server.redirect_uri,
                state=state,
                code_challenge=challenge,
                scopes=scopes,
                login_hint=hint,
            )
            open_browser(url, self.opener)
            code = server.wait(timeout)
            token = exchange_code(
                api_base_url=status.api_base_url,
                code=code,
                code_verifier=verifier,
                redirect_uri=server.redirect_uri,
                client_id=status.oauth_client_id,
                transport=self.transport,
            )
        finally:
            server.close()
        signed_in = normalize_email(str(token.get("email") or ""))
        if hint and signed_in != hint:
            raise IsolationError(
                "Google signed in a different account than the address you entered. That mailbox was not connected."
            )
        hint = signed_in
        if not has_gmail_modify(token.get("scopes")):
            raise NeedsReconnect(GMAIL_ACCESS_REQUIRED)
        self.tokens.save(hint, token)
        account = self.accounts.add(
            hint,
            connected_at=self.now().isoformat(),
            scopes=token.get("scopes") or scopes,
        )
        self.activity.write("account_connected", "Google sign-in completed. The password was not collected.", account=hint)
        self._save_settings()
        return account.to_dict()

    def reconnect(self, email: str) -> dict:
        return self.connect_google(email, purpose="connect")

    def _require_account(self, email: str | None) -> Account:
        key = email or self.accounts.active_email
        if not key:
            raise NeedsReconnect("Connect a Gmail account to continue.")
        return self.accounts.get(key)

    def _token(self, email: str) -> dict:
        payload = self.tokens.load(email)
        if not payload:
            self.accounts.mark(email, status="needs_reconnect")
            raise NeedsReconnect("This account needs to be reconnected.")
        expires_at = int(payload.get("expires_at") or 0)
        if expires_at <= int(self.now().timestamp()) + 60:
            status = self.startup_status()
            status.raise_if_blocked()
            try:
                payload = refresh_tokens(
                    api_base_url=status.api_base_url,
                    refresh_token=payload.get("refresh_token") or "",
                    client_id=status.oauth_client_id,
                    transport=self.transport,
                )
            except NeedsReconnect:
                self.accounts.mark(email, status="needs_reconnect")
                self.activity.write("token_expired", "Google access expired. Reconnect is required.", account=email, level="warning")
                raise
            self.tokens.save(email, payload)
            self.accounts.mark(email, status="connected")
        return payload

    def _api(self, email: str):
        payload = self._token(email)
        if self.gmail_factory:
            return self.gmail_factory(email, payload)
        if not has_gmail_modify(payload.get("scopes")):
            raise NeedsReconnect(GMAIL_ACCESS_REQUIRED)
        from eadl_gmail_cleaner.gmail.google_client import GoogleGmailService

        return GoogleGmailService(payload["access_token"])

    def _account_dir(self, email: str) -> Path:
        return ensure_dir(account_storage_dir(self.root, email))

    def _report_path(self, email: str) -> Path:
        return self._account_dir(email) / "scan.json"

    def _overview_path(self, email: str) -> Path:
        return self._account_dir(email) / "overview.json"

    def last_overview(self, email: str | None = None) -> dict | None:
        account = self._require_account(email)
        path = self._overview_path(account.email)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None

    def _exclusion_path(self, email: str) -> Path:
        return self._account_dir(email) / "exclusions.json"

    def exclusions(self, email: str) -> set[str]:
        path = self._exclusion_path(email)
        if not path.exists():
            return set()
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data.get("message_ids") or [])

    def _remember_messages(self, email: str, messages: list[dict]) -> None:
        bucket = self._listed_messages.setdefault(email, {})
        for item in messages:
            if item.get("id"):
                bucket[str(item["id"])] = item

    def indexed_messages(self, email: str) -> dict[str, dict]:
        found = dict(self._listed_messages.get(email, {}))
        report = self.last_report(email)
        if report:
            for item in report.messages:
                found.setdefault(item.id, item.to_dict())
        return found

    def _known_message_ids(self, email: str) -> set[str]:
        return set(self.indexed_messages(email))

    def exclude_messages(self, email: str, message_ids: list[str]) -> None:
        account = self._require_account(email)
        known = self._known_message_ids(account.email)
        if not known:
            raise NeedsReconnect("Look up this mailbox before excluding messages.")
        if not set(message_ids) <= known:
            raise IsolationError("One or more messages are not in this account's list.")
        current = self.exclusions(account.email)
        current.update(message_ids)
        path = self._exclusion_path(account.email)
        path.write_text(json.dumps({"message_ids": sorted(current)}, indent=2), encoding="utf-8")
        self.activity.write("messages_excluded", f"{len(message_ids)} message(s) will be left out of bulk cleanup.", account=account.email)

    def last_report(self, email: str | None = None) -> ScanReport | None:
        account = self._require_account(email)
        path = self._report_path(account.email)
        if not path.exists():
            return None
        return ScanReport.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def scan(self, email: str | None = None, *, full: bool = False, progress=None) -> dict:
        account = self._require_account(email)
        api = self._api(account.email)
        previous = None if full else self.last_report(account.email)
        report = scan_mailbox(
            api,
            account_email=account.email,
            now=self.now(),
            previous=previous,
            full=full or previous is None,
            large_message_bytes=self.settings.large_message_bytes,
            large_attachment_bytes=self.settings.large_attachment_bytes,
            progress=progress,
        )
        self._report_path(account.email).write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
        self.accounts.mark(account.email, history_id=report.history_id, last_scan_at=report.scanned_at, status="connected")
        self.activity.write(
            "scan_completed",
            f"Scanned {report.scanned} message(s). Errors: {len(report.errors)}.",
            account=account.email,
        )
        return report.to_dict()

    def _measured_sizes(self, api, ids: list[str]) -> tuple[int, int]:
        measured = 0
        sample_count = 0
        for start in range(0, len(ids), 50):
            raw = api.get_messages(ids[start : start + 50], message_format="minimal")
            measured += sum(int(item.get("sizeEstimate") or 0) for item in raw)
            sample_count += len(raw)
        return measured, sample_count

    def _measure_stat(self, api, stat: dict, query: str) -> None:
        count = int(stat.get("count") or 0)
        stat["estimated"] = False
        if count == 0:
            stat["bytes"] = 0
            return
        sample_limit = count if count <= folder_sizes.FOLDER_EXACT_LIMIT else min(count, 1000)
        try:
            ids = collect_message_ids(
                lambda q, token, page, service=api: service.list_messages(q, token, page),
                query=query,
                max_results=500,
                limit=sample_limit,
            )
            sample = folder_sizes.spread_sample(ids, folder_sizes.FOLDER_EXACT_LIMIT)
            measured, sample_count = self._measured_sizes(api, sample)
        except Exception as exc:
            stat["error"] = _size_failure(exc)
            return
        if sample_count == 0:
            stat["error"] = "Gmail did not return a size. Scan again."
            return
        total_bytes, estimated = folder_sizes.scale_measured_bytes(measured, sample_count, count)
        stat["bytes"] = total_bytes
        stat["estimated"] = estimated

    def _fill_visible_sizes(self, api, overview: dict) -> None:
        """Total sizeEstimate for rows small enough to read without a full mailbox download."""
        if not hasattr(api, "list_messages") or not hasattr(api, "get_messages"):
            return
        queries = {
            "categories": {
                "trash": "in:trash",
                "spam": "in:spam",
                "purchases": "category:purchases",
                "forums": "category:forums",
                "social": "category:social",
                "updates": "category:updates",
                "promotions": "category:promotions",
                "primary": "category:primary",
            },
            "filters": {
                "unread": "is:unread",
                "read": "-is:unread",
            },
        }
        for section, by_name in queries.items():
            for name, stat in (overview.get(section) or {}).items():
                count = int(stat.get("count") or 0)
                stat["estimated"] = False
                if count == 0:
                    stat["bytes"] = 0
                    continue
                query = by_name.get(name)
                if not query:
                    stat["error"] = "Size was not returned. Scan again."
                    continue
                sample_limit = count if count <= folder_sizes.FOLDER_EXACT_LIMIT else min(count, 1000)
                try:
                    ids = collect_message_ids(
                        lambda q, token, page, service=api: service.list_messages(q, token, page),
                        query=query,
                        max_results=500,
                        limit=sample_limit,
                    )
                    sample = folder_sizes.spread_sample(ids, folder_sizes.FOLDER_EXACT_LIMIT)
                    measured, sample_count = self._measured_sizes(api, sample)
                except Exception as exc:
                    stat["error"] = _size_failure(exc)
                    continue
                if count > 0 and sample_count == 0:
                    stat["error"] = "Gmail did not return a size. Scan again."
                    continue
                total_bytes, estimated = folder_sizes.scale_measured_bytes(measured, sample_count, count)
                stat["bytes"] = total_bytes
                stat["estimated"] = estimated
        inbox = overview.get("inbox")
        if isinstance(inbox, dict):
            self._measure_stat(api, inbox, "in:inbox")
        suggested = ("spam", "promotions", "social", "forums")
        overview["potential_savings_bytes"] = sum(
            int((overview.get("categories") or {}).get(name, {}).get("bytes") or 0) for name in suggested
        )
        overview["potential_savings_estimated"] = any(
            (overview.get("categories") or {}).get(name, {}).get("estimated") for name in suggested
        )
        inbox_error = isinstance(overview.get("inbox"), dict) and overview["inbox"].get("error")
        if inbox_error or any(stat.get("error") for section in queries for stat in (overview.get(section) or {}).values()):
            overview["note"] = (
                f"{overview.get('note') or ''} Some sizes were not returned because Gmail limited the read. Scan again for those rows."
            ).strip()

    def category_overview(self, email: str | None = None) -> dict:
        """Show Gmail's own category counts without downloading every message."""
        account = self._require_account(email)
        api = self._api(account.email)
        if not hasattr(api, "label_counts"):
            raise NeedsReconnect("Gmail label counts are unavailable for this account. Reconnect and allow Gmail access.")
        raw = api.label_counts()
        overview = overview_from_labels(raw.get("profile") or {}, raw.get("labels") or {})
        self._fill_visible_sizes(api, overview)
        self._overview_path(account.email).write_text(json.dumps(overview, indent=2), encoding="utf-8")
        self.activity.write("category_overview", overview["note"], account=account.email)
        return overview

    def account_roster(self, *, measure: bool = False) -> dict:
        """Up to ten Gmail accounts already connected on this computer."""
        if self.owner_profile() is None:
            raise ConfirmationRequired(
                "Enter the date of birth and the mobile number registered with Gmail before the account list is shown."
            )
        cache = self._load_roster_cache()
        rows = []
        for account in self.list_accounts()[:MAX_ACCOUNTS]:
            cached = cache.get(account["email"]) if isinstance(cache.get(account["email"]), dict) else {}
            messages = cached.get("messages")
            size_bytes = cached.get("size_bytes")
            limit_bytes = cached.get("limit_bytes")
            report = self.last_report(account["email"])
            overview = self.last_overview(account["email"])
            if report is not None and report.total_bytes:
                size_bytes = report.total_bytes
            elif overview and overview.get("total_bytes"):
                size_bytes = int(overview.get("total_bytes") or 0)
            if messages is None and overview and overview.get("scanned") is not None:
                messages = int(overview.get("scanned") or 0)
            if not measure:
                latest = self.removal_summary(account["email"]).get("latest") or {}
                if isinstance(latest, dict) and latest.get("total_size_bytes") is not None:
                    size_bytes = int(latest["total_size_bytes"])
                    if latest.get("total_limit_bytes") is not None:
                        limit_bytes = int(latest["total_limit_bytes"])
                if isinstance(latest, dict) and latest.get("total_messages") is not None:
                    messages = int(latest["total_messages"])
            if measure:
                try:
                    api = self._api(account["email"])
                    if hasattr(api, "get_profile"):
                        profile = api.get_profile() or {}
                        if profile.get("messagesTotal") is not None:
                            messages = int(profile.get("messagesTotal") or 0)
                    if hasattr(api, "about_storage"):
                        snapshot = snapshot_from_drive_about(api.about_storage())
                        if snapshot.total_used_bytes is not None:
                            size_bytes = snapshot.total_used_bytes
                        if snapshot.total_limit_bytes is not None:
                            limit_bytes = snapshot.total_limit_bytes
                except Exception:
                    pass
                cache[account["email"]] = {
                    "messages": messages,
                    "size_bytes": size_bytes,
                    "limit_bytes": limit_bytes,
                }
            rows.append(
                {
                    "email": account["email"],
                    "status": account["status"],
                    "messages": messages,
                    "size_bytes": size_bytes,
                    "limit_bytes": limit_bytes,
                    "active": account["email"] == self.accounts.active_email,
                }
            )
        if measure:
            self._save_roster_cache(cache)
            self.activity.write(
                "account_roster",
                f"Read message counts and storage size for {len(rows)} connected Gmail account(s).",
            )
        return {"accounts": rows, "limit": MAX_ACCOUNTS, "shown": len(rows)}

    def deeper_scan(self, email: str | None = None, *, limit: int = 100, continue_scan: bool = False) -> dict:
        """List one page of message ids and sizes so the selected mailbox can be cleaned."""
        account = self._require_account(email)
        api = self._api(account.email)
        bounded = max(1, min(int(limit), 100))
        token = self._deeper_page.get(account.email) if continue_scan else None
        mailbox_messages = self._mailbox_message_count(api)
        if continue_scan and not token:
            return {
                "email": account.email,
                "messages": [],
                "shown": 0,
                "mailbox_messages": mailbox_messages,
                "more": False,
            }
        page = api.list_messages("in:anywhere", token, bounded)
        ids = [str(item.get("id")) for item in (page.get("messages") or []) if item.get("id")]
        self._deeper_page[account.email] = page.get("nextPageToken") or None
        raws = api.get_messages(ids, message_format="metadata", metadata_headers=["Subject", "From", "Date"]) if ids else []
        rows = [
            parse_gmail_message(
                raw,
                now=self.now(),
                large_message_bytes=self.settings.large_message_bytes,
                large_attachment_bytes=self.settings.large_attachment_bytes,
            ).to_dict()
            for raw in raws
        ]
        self._remember_messages(account.email, rows)
        folders = []
        if not continue_scan:
            for state in SCAN_FOLDERS:
                preview = self.preview_read_state_folder(account.email, state=state)
                folders.append(
                    {
                        "state": state,
                        "count": preview["count"],
                        "bytes": preview["bytes"],
                        "estimated": bool(preview.get("estimated")),
                    }
                )
            self._remember_folder_sizes(account.email, folders)
        counted = [item for item in folders if item["state"] in {"unread", "read"}]
        total_bytes = sum(int(item["bytes"]) for item in counted)
        total_count = sum(int(item["count"]) for item in counted)
        self.activity.write(
            "deeper_scan",
            (
                f"Unread and read sizes: {total_count} message(s), {total_bytes} bytes. "
                f"Listed {len(rows)} message id(s)."
                if folders
                else f"Listed {len(rows)} message id(s) and sizes for cleanup selection."
            ),
            account=account.email,
        )
        return {
            "email": account.email,
            "messages": [
                {"id": item["id"], "size_bytes": item["size_bytes"], "subject": item.get("subject") or "", "sender": item.get("sender") or ""}
                for item in rows
            ],
            "shown": len(rows),
            "mailbox_messages": mailbox_messages,
            "more": bool(self._deeper_page.get(account.email)),
            "folders": folders,
            "total_count": total_count,
            "total_bytes": total_bytes,
        }

    def _folder_key(self, state: str) -> str:
        key = str(state or "").strip().lower()
        if key == "promotion":
            key = "promotions"
        if key not in FOLDER_QUERIES:
            raise ValueError("Choose a mail folder.")
        return key

    def _read_state_query(self, state: str) -> str:
        return FOLDER_QUERIES[self._folder_key(state)]

    def _remember_folder_sizes(self, email: str, folders: list[dict]) -> None:
        """Keep the latest folder sizes, including inbox, for the dashboard."""
        path = self._overview_path(email)
        overview: dict = {}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                loaded = {}
            if isinstance(loaded, dict):
                overview = loaded
        categories = overview.get("categories")
        if not isinstance(categories, dict):
            categories = {}
            overview["categories"] = categories
        filters = overview.get("filters")
        if not isinstance(filters, dict):
            filters = {}
            overview["filters"] = filters
        for item in folders:
            row = {
                "count": int(item.get("count") or 0),
                "bytes": int(item.get("bytes") or 0),
                "estimated": bool(item.get("estimated")),
            }
            state = str(item.get("state") or "")
            if state == "inbox":
                overview["inbox"] = row
            elif state in {"unread", "read"}:
                filters[state] = row
            elif state:
                categories[state] = row
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(overview, indent=2), encoding="utf-8")

    def _clear_deleted_folder(self, email: str, state: str, *, removed_bytes: int = 0, removed_count: int = 0) -> dict:
        """Drop a removed folder from the saved scan and reduce the inbox size."""
        path = self._overview_path(email)
        if not path.exists():
            return {}
        try:
            overview = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(overview, dict):
            return {}
        if state == "inbox":
            overview["inbox"] = {"count": 0, "bytes": 0, "estimated": False}
        else:
            section = "filters" if state in {"unread", "read"} else "categories"
            group = overview.get(section)
            if isinstance(group, dict) and isinstance(group.get(state), dict):
                group[state]["count"] = 0
                group[state]["bytes"] = 0
                group[state]["estimated"] = False
            if state in INBOX_PARTS:
                inbox = overview.get("inbox")
                if not isinstance(inbox, dict):
                    inbox = {"count": 0, "bytes": 0, "estimated": False}
                    overview["inbox"] = inbox
                if inbox.get("bytes") is not None:
                    inbox["bytes"] = max(0, int(inbox.get("bytes") or 0) - int(removed_bytes))
                inbox["count"] = max(0, int(inbox.get("count") or 0) - int(removed_count))
        path.write_text(json.dumps(overview, indent=2), encoding="utf-8")
        inbox = overview.get("inbox")
        return inbox if isinstance(inbox, dict) else {}

    def fetch_read_state(self, email: str | None = None, *, state: str, limit: int = 100, continue_scan: bool = False) -> dict:
        """One page of a mail folder that can be permanently deleted."""
        state = self._folder_key(state)
        query = FOLDER_QUERIES[state]
        account = self._require_account(email)
        api = self._api(account.email)
        bounded = max(1, min(int(limit), 100))
        pages = self._state_page.setdefault(account.email, {})
        token = pages.get(state) if continue_scan else None
        if continue_scan and not token:
            return {"email": account.email, "state": state, "messages": [], "shown": 0, "more": False}
        page = api.list_messages(query, token, bounded)
        ids = [str(item.get("id")) for item in (page.get("messages") or []) if item.get("id")]
        pages[state] = page.get("nextPageToken") or None
        raws = api.get_messages(ids, message_format="metadata", metadata_headers=["Subject", "From", "Date"]) if ids else []
        rows = [
            parse_gmail_message(
                raw,
                now=self.now(),
                large_message_bytes=self.settings.large_message_bytes,
                large_attachment_bytes=self.settings.large_attachment_bytes,
            ).to_dict()
            for raw in raws
        ]
        self._remember_messages(account.email, rows)
        self.activity.write(
            "read_state_listed",
            (
                f"Listed {len(rows)} message(s) from the {state} folder. "
                + ("The list is the whole Trash folder." if state == "trash" else "Starred and important mail stayed out of the list.")
            ),
            account=account.email,
        )
        return {
            "email": account.email,
            "state": state,
            "messages": [
                {
                    "id": item["id"],
                    "size_bytes": item["size_bytes"],
                    "subject": item.get("subject") or "",
                    "sender": item.get("sender") or "",
                }
                for item in rows
            ],
            "shown": len(rows),
            "more": bool(pages.get(state)),
        }

    def preview_read_state_folder(self, email: str | None = None, *, state: str) -> dict:
        """Count and measure every message in the folder, not only the visible page."""
        state = self._folder_key(state)
        account = self._require_account(email)
        api = self._api(account.email)
        query = self._read_state_query(state)
        ids = collect_message_ids(api.list_messages, query=query, max_results=500)
        seen: list[str] = []
        known: set[str] = set()
        for message_id in ids:
            if message_id not in known:
                known.add(message_id)
                seen.append(message_id)
        sample_ids = folder_sizes.spread_sample(seen, folder_sizes.FOLDER_EXACT_LIMIT)
        measured, returned = self._measured_sizes(api, sample_ids)
        if seen and returned == 0:
            raise NeedsReconnect("Gmail did not return sizes for this folder. Wait a minute and scan again.")
        total_bytes, estimated = folder_sizes.scale_measured_bytes(measured, returned, len(seen))
        samples = [{"content": "Message", "size_bytes": total_bytes}] if total_bytes else []
        plan = {"ids": seen, "bytes": total_bytes, "samples": samples, "estimated": estimated}
        self._folder_plan[(account.email, state)] = plan
        return {
            "email": account.email,
            "state": state,
            "count": len(seen),
            "bytes": total_bytes,
            "estimated": estimated,
            "samples": samples,
        }

    def permanent_delete_read_state_folder(self, email: str | None = None, *, state: str, confirmed: bool) -> dict:
        """Permanently delete one whole mail folder. Starred and important mail stay, except Trash which is removed entirely."""
        if not confirmed:
            raise ConfirmationRequired("The folder stays until you choose Yes to permanently delete it.")
        state = self._folder_key(state)
        account = self._require_account(email)
        payload = self._token(account.email)
        if not has_permanent_delete(payload.get("scopes")):
            raise NeedsReconnect(PERMANENT_DELETE_REQUIRED)
        plan = self._folder_plan.get((account.email, state))
        if not plan:
            preview = self.preview_read_state_folder(account.email, state=state)
            plan = {
                "ids": self._folder_plan[(account.email, state)]["ids"],
                "bytes": preview["bytes"],
                "samples": preview["samples"],
                "estimated": bool(preview.get("estimated")),
            }
        ids = list(plan["ids"])
        api = self._api(account.email)
        deleted: list[str] = []
        if hasattr(api, "batch_delete"):
            for start in range(0, len(ids), 1000):
                chunk = ids[start : start + 1000]
                api.batch_delete(chunk)
                deleted.extend(chunk)
        else:
            for message_id in ids:
                try:
                    api.delete_message(message_id)
                except MessageGone:
                    pass
                deleted.append(message_id)
        remaining = collect_message_ids(api.list_messages, query=self._read_state_query(state), max_results=500, limit=1)
        complete = not remaining
        total_messages = self._mailbox_message_count(api)
        total_size = None
        total_limit = None
        try:
            if hasattr(api, "about_storage"):
                snapshot = snapshot_from_drive_about(api.about_storage())
                total_size = snapshot.total_used_bytes
                total_limit = snapshot.total_limit_bytes
        except Exception:
            total_size = None
            total_limit = None
        self._forget_messages(account.email, ids)
        inbox_after: dict = {}
        if complete:
            inbox_after = self._clear_deleted_folder(
                account.email,
                state,
                removed_bytes=int(plan["bytes"]),
                removed_count=len(ids),
            )
        self._folder_plan.pop((account.email, state), None)
        self._state_page.setdefault(account.email, {})[state] = None
        label = "cleaned completely" if complete else "delete started"
        items = [{"content": f"{state.capitalize()} folder {label}", "size_bytes": int(plan["bytes"])}]
        recorded = self.record_removal(
            account.email,
            kind=state,
            items=items,
            complete=complete,
            folder_bytes=int(plan["bytes"]),
            folder_count=len(ids),
            total_size_bytes=total_size,
            total_limit_bytes=total_limit,
            total_messages=total_messages,
            estimated=bool(plan.get("estimated")),
        )
        cache = self._load_roster_cache()
        row = cache.get(account.email) if isinstance(cache.get(account.email), dict) else {}
        if total_messages is not None:
            row["messages"] = total_messages
        if total_size is not None:
            row["size_bytes"] = total_size
        if total_limit is not None:
            row["limit_bytes"] = total_limit
        cache[account.email] = row
        self._save_roster_cache(cache)
        stayed = "The whole Trash folder was removed." if state == "trash" else "Starred and important mail stayed."
        self.activity.write(
            "folder_deleted",
            (
                f"Permanently deleted the complete {state} folder, {len(ids)} message(s), {int(plan['bytes'])} bytes. "
                f"{'The folder is empty.' if complete else 'Some messages are still in that folder.'} "
                f"Saved size {int(plan['bytes'])} bytes. {stayed}"
            ),
            account=account.email,
        )
        return {
            "deleted": deleted,
            "count": len(ids),
            "bytes": int(plan["bytes"]),
            "estimated": bool(plan.get("estimated")),
            "complete": complete,
            "total_messages": total_messages,
            "total_size_bytes": total_size,
            "total_limit_bytes": total_limit,
            "removed": recorded,
            "inbox_bytes": inbox_after.get("bytes"),
            "inbox_count": inbox_after.get("count"),
            "inbox_estimated": bool(inbox_after.get("estimated")),
        }

    def move_read_state_folder(self, email: str | None = None, *, state: str, confirmed: bool) -> dict:
        """Move one whole mail folder to Trash and reduce the inbox size. Starred and important mail stay."""
        if not confirmed:
            raise ConfirmationRequired("The folder stays until you choose Yes to move it to Trash.")
        state = self._folder_key(state)
        if state == "trash":
            raise ValueError("Trash is already the Trash folder. Choose Inbox, Updates, Promotions, or Purchases.")
        account = self._require_account(email)
        plan = self._folder_plan.get((account.email, state))
        if not plan:
            preview = self.preview_read_state_folder(account.email, state=state)
            plan = self._folder_plan[(account.email, state)]
            plan = {**plan, "bytes": preview["bytes"], "estimated": preview.get("estimated")}
        ids = list(plan["ids"])
        api = self._api(account.email)
        moved: list[str] = []
        if hasattr(api, "batch_modify"):
            for start in range(0, len(ids), 1000):
                chunk = ids[start : start + 1000]
                api.batch_modify(chunk, add_labels=["TRASH"], remove_labels=["INBOX"])
                moved.extend(chunk)
        elif hasattr(api, "trash_message"):
            for message_id in ids:
                try:
                    api.trash_message(message_id)
                except MessageGone:
                    pass
                moved.append(message_id)
        else:
            raise NeedsReconnect("Gmail cannot move this folder to Trash from here. Reconnect and allow Gmail access.")
        remaining = collect_message_ids(api.list_messages, query=self._read_state_query(state), max_results=500, limit=1)
        complete = not remaining
        inbox_after: dict = {}
        if complete:
            inbox_after = self._clear_deleted_folder(
                account.email,
                state,
                removed_bytes=int(plan["bytes"]),
                removed_count=len(ids),
            )
        self._forget_messages(account.email, ids)
        self._folder_plan.pop((account.email, state), None)
        self._state_page.setdefault(account.email, {})[state] = None
        inbox_bytes = inbox_after.get("bytes")
        inbox_text = f"{int(inbox_bytes)} bytes" if inbox_bytes is not None else "not measured"
        self.activity.write(
            "folder_moved",
            (
                f"Moved the complete {state} folder to Trash, {len(ids)} message(s), {int(plan['bytes'])} bytes. "
                f"Inbox size is now {inbox_text}. Starred and important mail stayed. Nothing was permanently deleted."
            ),
            account=account.email,
        )
        return {
            "moved": moved,
            "count": len(ids),
            "bytes": int(plan["bytes"]),
            "estimated": bool(plan.get("estimated")),
            "complete": complete,
            "inbox_bytes": inbox_bytes,
            "inbox_count": inbox_after.get("count"),
            "inbox_estimated": bool(inbox_after.get("estimated")),
        }

    def record_removal(
        self,
        email: str,
        *,
        kind: str,
        items: list[dict],
        complete: bool = False,
        folder_bytes: int | None = None,
        folder_count: int | None = None,
        total_size_bytes: int | None = None,
        total_limit_bytes: int | None = None,
        total_messages: int | None = None,
        estimated: bool = False,
    ) -> dict:
        """Remember size and content of mail that was permanently deleted on this computer."""
        account = self._require_account(email)
        cleaned = []
        for item in items:
            content = str(item.get("content") or "").strip() or "(no subject)"
            cleaned.append({"content": content[:180], "size_bytes": int(item.get("size_bytes") or 0)})
        path = self.root / "removals.json"
        store: dict = {}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                loaded = {}
            if isinstance(loaded, dict):
                store = loaded
        current = store.get(account.email) if isinstance(store.get(account.email), dict) else {}
        batch_bytes = sum(item["size_bytes"] for item in cleaned)
        batch_count = int(folder_count) if folder_count is not None else len(cleaned)
        if folder_bytes is not None:
            batch_bytes = int(folder_bytes)
        current["total_bytes"] = int(current.get("total_bytes") or 0) + batch_bytes
        current["total_count"] = int(current.get("total_count") or 0) + batch_count
        current["latest"] = {
            "kind": kind,
            "at": self.now().isoformat(),
            "bytes": batch_bytes,
            "count": batch_count,
            "complete": bool(complete),
            "items": cleaned[:100],
            "total_size_bytes": total_size_bytes,
            "total_limit_bytes": total_limit_bytes,
            "total_messages": total_messages,
            "estimated": bool(estimated),
        }
        store[account.email] = current
        path.write_text(json.dumps(store, indent=2), encoding="utf-8")
        self.activity.write(
            "removal_recorded",
            f"Permanently removed {len(cleaned)} {kind} item(s), {batch_bytes} bytes. They cannot be restored.",
            account=account.email,
        )
        return current

    def removal_summary(self, email: str | None) -> dict:
        empty = {"total_bytes": 0, "total_count": 0, "latest": None}
        if not email:
            return empty
        path = self.root / "removals.json"
        if not path.exists():
            return empty
        try:
            store = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return empty
        current = store.get(email) if isinstance(store, dict) else None
        if not isinstance(current, dict):
            return empty
        return {
            "total_bytes": int(current.get("total_bytes") or 0),
            "total_count": int(current.get("total_count") or 0),
            "latest": current.get("latest") if isinstance(current.get("latest"), dict) else None,
        }

    def _mailbox_message_count(self, api) -> int | None:
        if not hasattr(api, "get_profile"):
            return None
        profile = api.get_profile() or {}
        if profile.get("messagesTotal") is None:
            return None
        return int(profile.get("messagesTotal") or 0)

    def _roster_cache_path(self) -> Path:
        return self.root / "roster_cache.json"

    def _load_roster_cache(self) -> dict:
        path = self._roster_cache_path()
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_roster_cache(self, cache: dict) -> None:
        self._roster_cache_path().write_text(json.dumps(cache, indent=2), encoding="utf-8")

    def run_automatic(self, email: str | None = None) -> dict:
        """Scan, move suggested mail to Trash, then compress large attachments locally."""
        from eadl_gmail_cleaner.gmail.classifier import is_suggested_cleanup

        report = self.scan(email)
        account = self._require_account(email)
        scanned = self.last_report(account.email)
        excluded = self.exclusions(account.email)
        cleanup_ids = [
            item.id
            for item in (scanned.messages if scanned else [])
            if is_suggested_cleanup(item) and item.id not in excluded
        ]
        trashed: list[str] = []
        if cleanup_ids:
            trashed = self.cleanup(account.email, cleanup_ids, confirmed=True)["trashed"]
        trashed_ids = set(trashed)
        trashed_bytes = sum(item.size_bytes for item in (scanned.messages if scanned else []) if item.id in trashed_ids)
        candidates = self.attachment_candidates(account.email)["attachments"]
        archived: list[dict] = []
        if candidates:
            archived = self.archive_local(account.email, candidates, confirmed=True)["entries"]
        subscription = self.cloud_subscription(account.email)
        uploaded = 0
        if subscription.get("status") == "active":
            cloud = "included"
            if archived:
                try:
                    uploaded = self._upload_compressed(account.email, archived)
                except Exception:
                    cloud = "subscription_required"
                    uploaded = 0
        else:
            cloud = "subscription_required"
        result = {
            "scanned": report["scanned"],
            "trashed_count": len(trashed),
            "trashed_bytes": trashed_bytes,
            "compressed_count": len(archived),
            "compressed_bytes": sum(int(item.get("stored_size") or 0) for item in archived),
            "original_bytes": sum(int(item.get("original_size") or 0) for item in archived),
            "uploaded_count": uploaded,
            "cloud": cloud,
            "gmail_space": (
                "Spam, promotions, social, and forums mail was moved to Gmail Trash when it was not starred or important. "
                "Primary, purchases, updates, starred, and important mail stayed in the mailbox. "
                "Nothing was permanently deleted. "
                "Compressed copies stay on this computer. "
                "This does not add Google One storage, and mail in Trash can still count for up to 30 days."
            ),
        }
        self.last_automatic = result
        self.activity.write(
            "automatic_cleanup",
            f"Moved {result['trashed_count']} suggested message(s) to Trash. Compressed {result['compressed_count']} attachment(s). Cloud: {cloud}.",
            account=account.email,
        )
        return result

    def _upload_compressed(self, email: str, entries: list[dict]) -> int:
        archive = LocalArchive(self._account_dir(email))
        items = []
        for entry in entries:
            blob = (archive.files / f"{entry['id']}.bin").read_bytes()
            name = entry.get("original_filename") or "attachment"
            if entry.get("compressed") and not name.endswith(".gz"):
                name = f"{name}.gz"
            items.append(
                {
                    "filename": name,
                    "mime_type": "application/gzip" if entry.get("compressed") else (entry.get("mime_type") or "application/octet-stream"),
                    "data": blob,
                    "message_id": entry["message_id"],
                }
            )
        finished = self.cloud_upload(email, items, confirmed=True)
        return len(finished["objects"])

    def free_gmail_space(self, email: str | None = None, *, confirmed: bool) -> dict:
        account = self._require_account(email)
        message_ids = sorted({item["message_id"] for item in self.list_local_archives(account.email) if item.get("verified")})
        if not message_ids:
            return {"trashed": [], "action": "trash"}
        return self.cleanup(account.email, message_ids, confirmed=confirmed, archive_required_ids=message_ids)

    def category_messages(self, email: str, category: str) -> list[dict]:
        report = self.last_report(email)
        if report is None:
            return []
        return [item.to_dict() for item in report.messages if item.primary_category == category]

    def fetch_cleanup_messages(self, email: str | None = None, category: str | None = None) -> list[dict]:
        """A short cleanup list from Gmail search. A full mailbox download is not required."""
        account = self._require_account(email)
        if category and category != "trash":
            saved = self.category_messages(account.email, category)
            if saved:
                self._remember_messages(account.email, saved)
                return saved
        queries = {
            "trash": "in:trash",
            "spam": "in:spam -is:starred -is:important",
            "promotions": "category:promotions -is:starred -is:important -in:trash",
            "social": "category:social -is:starred -is:important -in:trash",
            "forums": "category:forums -is:starred -is:important -in:trash",
            "updates": "category:updates -is:starred -is:important -in:trash",
            "purchases": "category:purchases -is:starred -is:important -in:trash",
            "primary": "category:primary -is:starred -is:important -in:trash",
        }
        query = queries.get(category or "", "(in:spam OR category:promotions OR category:social OR category:forums) -is:starred -is:important -in:trash")
        api = self._api(account.email)
        ids = collect_message_ids(api.list_messages, query=query, max_results=50, limit=40)
        raws = api.get_messages(ids, message_format="metadata", metadata_headers=["Subject", "From", "Date"])
        rows = [
            parse_gmail_message(
                raw,
                now=self.now(),
                large_message_bytes=self.settings.large_message_bytes,
                large_attachment_bytes=self.settings.large_attachment_bytes,
            ).to_dict()
            for raw in raws
        ]
        self._remember_messages(account.email, rows)
        return rows

    def fetch_large_messages(self, email: str | None = None, *, live: bool = False) -> list[dict]:
        """Emails at or above the large-message setting, without scanning the whole mailbox."""
        account = self._require_account(email)
        if not live:
            cached = self._large_message_cache.get(account.email)
            if cached is not None:
                return cached
            report = self.last_report(account.email)
            if report and any("large_message" in item.flags for item in report.messages):
                rows = self.large_messages(account.email)
                self._remember_messages(account.email, rows)
                self._large_message_cache[account.email] = rows
                return rows
        minimum = self.settings.large_message_bytes
        api = self._api(account.email)
        ids = collect_message_ids(
            api.list_messages,
            query=f"larger:{minimum} -in:trash",
            max_results=500,
            limit=500,
        )
        raws = api.get_messages(ids, message_format="metadata", metadata_headers=["Subject", "From", "Date"])
        rows = []
        for raw in raws:
            view = parse_gmail_message(
                raw,
                now=self.now(),
                large_message_bytes=minimum,
                large_attachment_bytes=self.settings.large_attachment_bytes,
            )
            if view.size_bytes >= minimum:
                rows.append(view.to_dict())
        rows.sort(key=lambda item: item["size_bytes"], reverse=True)
        self._remember_messages(account.email, rows)
        self._large_message_cache[account.email] = rows
        return rows

    def fetch_attachment_candidates(self, email: str | None = None, *, live: bool = False) -> dict:
        """Matching attachment types at or above the large-attachment setting."""
        account = self._require_account(email)
        if not live:
            cached = self._attachment_cache.get(account.email)
            if cached is not None:
                return cached
            report = self.last_report(account.email)
            if report and report.messages:
                payload = self.attachment_candidates(account.email)
                self._attachment_cache[account.email] = payload
                return payload
        minimum = self.settings.large_attachment_bytes
        api = self._api(account.email)
        ids = collect_message_ids(
            api.list_messages,
            query=attachment_search_query(self.settings.attachment_extensions, minimum),
            max_results=100,
            limit=200,
        )
        raws = api.get_messages(ids, message_format="full")
        messages = []
        for raw in raws:
            view = parse_gmail_message(
                raw,
                now=self.now(),
                large_message_bytes=self.settings.large_message_bytes,
                large_attachment_bytes=minimum,
            )
            messages.append(view.to_dict())
        self._remember_messages(account.email, messages)
        rows = [
            item
            for item in matching_attachments(
                messages,
                extensions=self.settings.attachment_extensions,
                excluded_message_ids=self.exclusions(account.email),
            )
            if int(item.get("size_bytes") or 0) >= minimum
        ]
        payload = {"attachments": rows, "estimated_bytes": estimate_cloud_bytes(rows)}
        self._attachment_cache[account.email] = payload
        return payload

    def large_messages(self, email: str) -> list[dict]:
        report = self.last_report(email)
        if report is None:
            return []
        excluded = self.exclusions(email)
        rows = [
            item.to_dict()
            for item in report.messages
            if "large_message" in item.flags and item.id not in excluded
        ]
        rows.sort(key=lambda item: item["size_bytes"], reverse=True)
        return rows

    def attachment_candidates(self, email: str) -> dict:
        report = self.last_report(email)
        messages = [item.to_dict() for item in report.messages] if report else []
        rows = matching_attachments(
            messages,
            extensions=self.settings.attachment_extensions,
            excluded_message_ids=self.exclusions(email),
        )
        return {"attachments": rows, "estimated_bytes": estimate_cloud_bytes(rows)}

    def threshold_status(self, email: str) -> dict:
        report = self.last_report(email)
        measured = report.total_bytes if report else None
        quota = None
        try:
            api = self._api(email)
            if hasattr(api, "about_storage"):
                quota = snapshot_from_drive_about(api.about_storage()).total_used_bytes
        except Exception:
            quota = None
        notice = threshold_notice(
            measured_gmail_bytes=measured,
            quota_used_bytes=quota,
            threshold_bytes=self.settings.threshold_bytes,
        )
        return notice.to_dict()

    def cleanup_preview(self, email: str, message_ids: list[str]) -> dict:
        messages = list(self.indexed_messages(email).values())
        if not messages:
            raise NeedsReconnect("Look up this mailbox before reviewing a cleanup.")
        preview = preview_cleanup(messages, message_ids)
        preview["excluded"] = sorted(self.exclusions(email).intersection(message_ids))
        preview["permanent_delete"] = False
        return preview

    def cleanup(self, email: str, message_ids: list[str], *, confirmed: bool, archive_required_ids: list[str] | None = None) -> dict:
        if not confirmed:
            raise ConfirmationRequired("Cleanup stays paused until you choose Yes on the confirmation summary.")
        account = self._require_account(email)
        known = self._known_message_ids(account.email)
        if not known:
            raise NeedsReconnect("Look up this mailbox before cleaning it.")
        archive = LocalArchive(self._account_dir(account.email))
        verified = archive.verified_message_ids(account.email)
        api = self._api(account.email)
        result = execute_trash(
            api.trash_message,
            message_ids=message_ids,
            known_ids=known,
            confirmed=True,
            verified_archive_ids=verified,
            archive_required_ids=set(archive_required_ids or []),
        )
        self.activity.write(
            "moved_to_trash",
            f"Moved {len(result.trashed)} message(s) to Gmail Trash. Nothing was permanently deleted.",
            account=account.email,
        )
        return result.to_dict()

    def _message_still_present(self, api, message_id: str) -> bool:
        if not hasattr(api, "message_labels"):
            return False
        try:
            api.message_labels(message_id)
        except MessageGone:
            return False
        return True

    def _forget_messages(self, email: str, message_ids: list[str]) -> None:
        gone = {str(item) for item in message_ids if item}
        if not gone:
            return
        bucket = self._listed_messages.get(email)
        if bucket:
            for message_id in gone:
                bucket.pop(message_id, None)
        cached = self._large_message_cache.get(email)
        if cached is not None:
            self._large_message_cache[email] = [item for item in cached if str(item.get("id")) not in gone]
        attachments = self._attachment_cache.get(email)
        if isinstance(attachments, dict):
            rows = [item for item in attachments.get("attachments") or [] if str(item.get("message_id")) not in gone]
            attachments["attachments"] = rows
            attachments["estimated_bytes"] = estimate_cloud_bytes(rows)
        path = self._report_path(email)
        if not path.exists():
            return
        report = ScanReport.from_dict(json.loads(path.read_text(encoding="utf-8")))
        report.messages = [item for item in report.messages if item.id not in gone]
        path.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")

    def permanent_delete_preview(self, email: str, message_ids: list[str], *, require_trash: bool = True) -> dict:
        messages = list(self.indexed_messages(email).values())
        if not messages:
            raise NeedsReconnect("Look up Trash before permanently deleting mail.")
        return preview_permanent_delete(messages, message_ids, require_trash=require_trash)

    def permanent_delete(self, email: str, message_ids: list[str], *, confirmed: bool, require_trash: bool = True) -> dict:
        if not confirmed:
            raise ConfirmationRequired("Trash stays as it is until you choose Yes to permanently delete.")
        account = self._require_account(email)
        indexed = self.indexed_messages(account.email)
        if not indexed:
            raise NeedsReconnect("Look up Trash before permanently deleting mail.")
        selected = []
        seen: set[str] = set()
        for message_id in message_ids:
            if message_id in seen:
                continue
            seen.add(message_id)
            item = indexed.get(message_id)
            if item is None:
                raise IsolationError("One or more messages are not in this account's list.")
            selected.append(item)
        payload = self._token(account.email)
        if not has_permanent_delete(payload.get("scopes")):
            raise NeedsReconnect(PERMANENT_DELETE_REQUIRED)
        api = self._api(account.email)
        already_gone: list[str] = []
        fresh: list[dict] = []
        for item in selected:
            current = dict(item)
            if hasattr(api, "message_labels"):
                try:
                    live = api.message_labels(str(item["id"]))
                except MessageGone:
                    already_gone.append(str(item["id"]))
                    continue
                if require_trash and "TRASH" not in (live.get("label_ids") or []):
                    raise IsolationError("Only messages already in Trash can be permanently deleted.")
                current["id"] = live["id"]
                current["label_ids"] = list(live["label_ids"])
                if "TRASH" in (live.get("label_ids") or []):
                    current["primary_category"] = "trash"
            fresh.append(current)
        result = execute_permanent_delete(api.delete_message, messages=fresh, confirmed=True, require_trash=require_trash)
        lingering = [message_id for message_id in result.deleted if self._message_still_present(api, message_id)]
        if lingering and hasattr(api, "batch_delete"):
            try:
                api.batch_delete(lingering)
            except MessageGone:
                pass
            lingering = [message_id for message_id in lingering if self._message_still_present(api, message_id)]
        if lingering:
            raise Exception(
                "Gmail still has the selected mail, including its attachments. "
                "It was not permanently deleted, so it could still be restored. Allow full Gmail access and try Yes again."
            )
        gone = already_gone + list(result.already_gone)
        self._forget_messages(account.email, list(result.deleted) + gone)
        where = "from Trash" if require_trash else "without Trash. The messages and their attachments cannot be restored"
        self.activity.write(
            "permanently_deleted",
            f"Permanently deleted {len(result.deleted)} message(s) {where}. {len(gone)} were already gone.",
            account=account.email,
        )
        payload = result.to_dict()
        payload["already_gone"] = gone
        return payload

    def archive_local(self, email: str, items: list[dict], *, confirmed: bool) -> dict:
        if not confirmed:
            raise ConfirmationRequired("Nothing is archived until you confirm this archive.")
        account = self._require_account(email)
        known = self.indexed_messages(account.email)
        api = None
        archive = LocalArchive(self._account_dir(account.email))
        stored = []
        for item in items:
            message_id = item["message_id"]
            message = known.get(message_id)
            if message is None:
                raise IsolationError("That message is not in this account's list.")
            data = item.get("data")
            if data is None:
                if api is None:
                    api = self._api(account.email)
                fetched = api.get_attachment(message_id, item["attachment_id"])
                data = decode_attachment_data(fetched["data"])
            entry = archive.store(
                account_email=account.email,
                message_id=message_id,
                thread_id=str(message.get("thread_id") or ""),
                subject=str(message.get("subject") or ""),
                sender=str(message.get("sender") or ""),
                date=message.get("date"),
                filename=item.get("filename") or "attachment",
                mime_type=item.get("mime_type") or "application/octet-stream",
                data=data,
                confirmed=True,
            )
            stored.append(entry)
        self.activity.write("local_archive", f"Archived {len(stored)} attachment(s) on this device.", account=account.email)
        return {"entries": stored, "trash_unchanged": True}

    def list_local_archives(self, email: str) -> list[dict]:
        account = self._require_account(email)
        return LocalArchive(self._account_dir(account.email)).list_entries(account.email)

    def restore_local(self, email: str, archive_id: str, dest: Path, *, allow_repeat: bool = False) -> dict:
        account = self._require_account(email)
        result = LocalArchive(self._account_dir(account.email)).restore(
            account.email, archive_id, dest, allow_repeat=allow_repeat
        )
        self.activity.write("local_restore", f"Restored archive {archive_id}.", account=account.email)
        result["limitation"] = RESTORE_LIMITATION
        return result

    def storage_snapshot(self, email: str) -> dict:
        account = self._require_account(email)
        payload = self._token(account.email)
        if "https://www.googleapis.com/auth/drive.metadata.readonly" not in set(payload.get("scopes") or []):
            from eadl_gmail_cleaner.gmail.storage_monitor import StorageSnapshot

            snap = StorageSnapshot(
                total_limit_bytes=None,
                total_used_bytes=None,
                drive_used_bytes=None,
                drive_trash_bytes=None,
                gmail_used_bytes=None,
                photos_used_bytes=None,
                unavailable={
                    "total": "Google storage access has not been granted. Open Storage and allow the separate storage permission.",
                    "drive": "Google Drive usage is unavailable until storage access is granted.",
                    "gmail": "Gmail's separate quota is not published by the API used here.",
                    "photos": "Google Photos usage is not published by the API used here.",
                },
            )
            return snap.to_dict()
        api = self._api(account.email)
        try:
            about = api.about_storage()
        except Exception:
            about = None
        return snapshot_from_drive_about(about).to_dict()

    def _cloud(self, email: str):
        status = self.startup_status()
        if not status.api_base_url:
            return DemoCloud(self._account_dir(email))
        status.raise_if_blocked()
        payload = self._token(email)
        return CloudApi(status.api_base_url, payload.get("session_token") or "", transport=self.transport)

    def cloud_archives(self, email: str) -> list[dict]:
        try:
            return self._cloud(email).archives()
        except Exception:
            return []

    def copy_local_archives_to_cloud(self, email: str | None = None, *, confirmed: bool) -> dict:
        if not confirmed:
            raise ConfirmationRequired("Nothing is copied into the demo trial until you confirm it.")
        account = self._require_account(email)
        archive = LocalArchive(self._account_dir(account.email))
        stored = self._upload_local_entries(account.email, archive.list_entries(account.email))
        self.activity.write("demo_cloud_copy", f"Copied {len(stored)} local archive(s) into the demo trial.", account=account.email)
        return {"objects": stored}

    def _upload_local_entries(self, email: str, entries: list[dict]) -> list[dict]:
        archive = LocalArchive(self._account_dir(email))
        cloud = self._cloud(email)
        stored = []
        for entry in entries:
            blob = (archive.files / f"{entry['id']}.bin").read_bytes()
            data = maybe_decompress(blob, bool(entry.get("compressed")))
            stored.append(
                cloud.upload(
                    filename=entry.get("original_filename") or "attachment",
                    mime_type=entry.get("mime_type") or "application/octet-stream",
                    data=data,
                    message_id=entry["message_id"],
                    confirmed=True,
                )
            )
        return stored

    def _space_offer_path(self, email: str) -> Path:
        return self._account_dir(email) / "space_offer.json"

    def last_space_offer(self, email: str | None = None) -> dict | None:
        account = self._require_account(email)
        path = self._space_offer_path(account.email)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None

    def one_click(self, email: str | None = None, *, confirmed: bool) -> dict:
        """Trash suggested mail, keep local and trial-cloud copies, and record the space offer.

        Starred, important, primary, purchases, and updates are not in the search.
        Nothing is permanently deleted, and no card is charged.
        """
        if not confirmed:
            raise ConfirmationRequired("One click stays paused until you choose Yes.")
        account = self._require_account(email)
        rows = self.fetch_cleanup_messages(account.email)
        ids = [str(item["id"]) for item in rows if item.get("id")]
        trashed: list[str] = []
        if ids:
            trashed = self.cleanup(account.email, ids, confirmed=True)["trashed"]
        local = self.list_local_archives(account.email)
        archived_now = 0
        if not local:
            candidates = self.fetch_attachment_candidates(account.email).get("attachments") or []
            if candidates:
                self.archive_local(account.email, [candidates[0]], confirmed=True)
                archived_now = 1
                local = self.list_local_archives(account.email)
        already = {item.get("message_id") for item in self.cloud_archives(account.email)}
        pending = [entry for entry in local if entry.get("message_id") not in already]
        copied = self._upload_local_entries(account.email, pending) if pending else []
        try:
            snap = self.storage_snapshot(account.email)
        except Exception:
            snap = {}
        offer = offer_for_quota(snap.get("total_limit_bytes") if isinstance(snap, dict) else None)
        self._space_offer_path(account.email).write_text(json.dumps(offer, indent=2), encoding="utf-8")
        self.activity.write(
            "one_click",
            f"Moved {len(trashed)} suggested message(s) to Trash. Local new: {archived_now}. Cloud copied: {len(copied)}. Offer: {offer['eadl_pay']} {offer['currency']}.",
            account=account.email,
        )
        return {
            "trashed": trashed,
            "trashed_count": len(trashed),
            "archived_now": archived_now,
            "local_count": len(local),
            "cloud_copied": len(copied),
            "offer": offer,
            "permanent_delete": False,
            "charged": False,
        }

    def space_extension(self, email: str | None = None) -> dict:
        """Google space to pay for, plus the EADL Services discount. Nothing is charged here."""
        account = self._require_account(email)
        limit = None
        try:
            snap = self.storage_snapshot(account.email)
            limit = snap.get("total_limit_bytes") if isinstance(snap, dict) else None
        except Exception:
            snap = {}
        offer = offer_for_quota(limit if isinstance(limit, int) else None)
        saved = self.last_space_offer(account.email)
        return {
            "offer": offer,
            "accepted": bool(saved),
            "charged": False,
            "google_plans_url": offer["plans_url"],
            "storage": snap if isinstance(snap, dict) else {},
        }

    def accept_space_offer(self, email: str | None = None, *, confirmed: bool) -> dict:
        """Record the EADL Services discount. Google space is still paid on Google's page."""
        if not confirmed:
            raise ConfirmationRequired("The EADL Services discount stays unapplied until you choose Yes.")
        account = self._require_account(email)
        offer = dict(self.space_extension(account.email)["offer"])
        offer["accepted"] = True
        offer["charged"] = False
        self._space_offer_path(account.email).write_text(json.dumps(offer, indent=2), encoding="utf-8")
        self.activity.write(
            "space_offer",
            f"EADL Services discount accepted: ${offer['eadl_pay']} after ${offer['eadl_discount']} off. Google space is paid on Google's page.",
            account=account.email,
        )
        return offer

    def cloud_subscription(self, email: str) -> dict:
        try:
            return self._cloud(email).subscription()
        except Exception as exc:
            return {"available": False, "detail": str(exc)}

    def cloud_quote(self, email: str) -> dict:
        return self._cloud(email).quote()

    def cloud_checkout(self, email: str, quote_id: str, *, consent: bool) -> dict:
        result = self._cloud(email).checkout(quote_id=quote_id, consent=consent)
        self.activity.write("billing_checkout", "A subscription checkout was submitted with explicit consent.", account=email)
        return result

    def cloud_upload(self, email: str, items: list[dict], *, confirmed: bool) -> dict:
        if not confirmed:
            raise ConfirmationRequired("Nothing is uploaded until you confirm this cloud archive.")
        account = self._require_account(email)
        cloud = self._cloud(account.email)
        finished = []
        for item in items:
            data = item.get("data")
            if data is None:
                raise ConfirmationRequired("Cloud upload needs the attachment bytes from an approved local read.")
            finished.append(
                cloud.upload(
                    filename=item.get("filename") or "attachment",
                    mime_type=item.get("mime_type") or "application/octet-stream",
                    data=data,
                    message_id=item["message_id"],
                    confirmed=True,
                )
            )
        self.activity.write("cloud_upload", f"Uploaded {len(finished)} verified object(s).", account=account.email)
        return {"objects": finished, "gmail_unchanged": True}

    def activity_feed(self, email: str | None = None) -> list[dict]:
        return self.activity.read(email)

    def dashboard(self) -> dict:
        accounts = self.list_accounts()
        active = self.active_account()
        report = None
        overview = None
        local_bytes = 0
        gmail_used = None
        gmail_limit = None
        if active:
            report = self.last_report(active["email"])
            overview = self.last_overview(active["email"])
            local_bytes = LocalArchive(self._account_dir(active["email"])).total_bytes(active["email"])
            if report is not None and report.total_bytes:
                gmail_used = report.total_bytes
            elif overview:
                try:
                    snap = self.storage_snapshot(active["email"])
                except Exception:
                    snap = {}
                gmail_used = snap.get("total_used_bytes")
                gmail_limit = snap.get("total_limit_bytes")
        cloud_label = "Unavailable"
        subscription_label = "Unavailable"
        if active:
            subscription = self.cloud_subscription(active["email"])
            if subscription.get("available") is False:
                cloud_label = "Unavailable"
                subscription_label = subscription.get("detail") or "Unavailable"
            else:
                used = subscription.get("used_bytes")
                cloud_label = str(used) if used is not None else "Unavailable"
                subscription_label = subscription.get("status") or "Unavailable"
            offer = self.last_space_offer(active["email"])
            if offer:
                subscription_label = f"${offer['eadl_pay']} EADL · {offer['next_plan_name']}"
        scanned = report.scanned if report else int((overview or {}).get("scanned") or 0)
        if report is not None and report.potential_savings_bytes:
            savings = report.potential_savings_bytes
            savings_estimated = False
        else:
            savings = int((overview or {}).get("potential_savings_bytes") or 0)
            savings_estimated = bool((overview or {}).get("potential_savings_estimated"))
        removed = self.removal_summary(active["email"] if active else None)
        inbox = (overview or {}).get("inbox") if isinstance((overview or {}).get("inbox"), dict) else {}
        latest = removed.get("latest") if isinstance(removed.get("latest"), dict) else None
        if latest and latest.get("total_size_bytes") is not None:
            gmail_used = int(latest["total_size_bytes"])
            if latest.get("total_limit_bytes") is not None:
                gmail_limit = int(latest["total_limit_bytes"])
        if latest and latest.get("total_messages") is not None:
            scanned = int(latest["total_messages"])
        return {
            "accounts": len(accounts),
            "active_email": active["email"] if active else None,
            "scanned": scanned,
            "potential_savings_bytes": savings,
            "potential_savings_estimated": savings_estimated,
            "saved_bytes": int(removed.get("total_bytes") or 0),
            "local_archive_bytes": local_bytes,
            "cloud_archive": cloud_label,
            "subscription": subscription_label,
            "gmail_used_bytes": gmail_used,
            "gmail_limit_bytes": gmail_limit,
            "inbox_bytes": inbox.get("bytes") if inbox else None,
            "inbox_count": inbox.get("count") if inbox else None,
            "inbox_estimated": bool(inbox.get("estimated")) if inbox else False,
            "gmail_messages": scanned if overview or report else None,
            "configured": self.startup_status().ok,
            "removed": removed,
        }

    def privacy_text(self) -> str:
        path = Path(__file__).resolve().parents[1] / "resources" / "privacy_notice.txt"
        if path.exists():
            return path.read_text(encoding="utf-8")
        return "The privacy notice file is missing from this installation."

    def restore_limitation(self) -> str:
        return RESTORE_LIMITATION


def build_controller(root: Path, **kwargs) -> Controller:
    if "token_store" not in kwargs:
        kwargs["token_store"] = MemoryTokenStore() if kwargs.get("memory_tokens") else KeyringTokenStore()
    kwargs.pop("memory_tokens", None)
    return Controller(root, **kwargs)
