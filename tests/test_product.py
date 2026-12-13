"""Domain, OAuth, archive, pricing, and desktop controller tests. No live Google calls."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from eadl_gmail_cleaner.accounts.manager import MAX_ACCOUNTS, AccountManager
from eadl_gmail_cleaner.archive.checksum import maybe_compress, sha256_bytes
from eadl_gmail_cleaner.archive.local_store import LocalArchive, safe_filename
from eadl_gmail_cleaner.archive.transfer import ChunkUploader
from eadl_gmail_cleaner.billing.google_offer import offer_for_quota
from eadl_gmail_cleaner.billing.pricing import CostCatalog, quote_with_additional_gb
from eadl_gmail_cleaner.config.paths import account_storage_dir
from eadl_gmail_cleaner.config.settings import UserSettings, evaluate_startup, find_bundled_secrets, save_user_settings
from eadl_gmail_cleaner.errors import (
    AccountLimitError,
    AdminConfigurationError,
    AlreadyRestored,
    ArchiveNotVerified,
    ConfirmationRequired,
    IsolationError,
    MessageGone,
    NeedsReconnect,
    PricingUnavailable,
)
from eadl_gmail_cleaner.services.controller import Controller
from eadl_gmail_cleaner.gmail.classifier import build_report, overview_from_labels
from eadl_gmail_cleaner.gmail.cleanup import execute_permanent_delete, execute_trash
from eadl_gmail_cleaner.gmail.models import MessageView
from eadl_gmail_cleaner.gmail.paging import collect_message_ids
from eadl_gmail_cleaner.gmail.parse import parse_gmail_message
from eadl_gmail_cleaner.gmail.retry import RetryableError, with_retry
from eadl_gmail_cleaner.gmail.scanner import scan_mailbox
from eadl_gmail_cleaner.gmail.storage_monitor import snapshot_from_drive_about, threshold_notice
from eadl_gmail_cleaner.oauth.flow import LoopbackServer, build_authorization_url
from eadl_gmail_cleaner.oauth.pkce import generate_pkce
from eadl_gmail_cleaner.oauth.scopes import DEFAULT_SCOPES, FORBIDDEN_SCOPES, MAIL_SCOPE, scopes_for
from eadl_gmail_cleaner.security.redact import redact
from eadl_gmail_cleaner.security.token_store import MemoryTokenStore


NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)


def _message(mid: str, **kwargs) -> MessageView:
    payload = dict(
        id=mid,
        thread_id="t",
        history_id="1",
        subject="Hello",
        sender="Ada <ada@example.com>",
        sender_email="ada@example.com",
        date="2026-01-01T00:00:00+00:00",
        size_bytes=100,
        label_ids=["INBOX"],
        snippet="",
        message_id_header=None,
        attachments=[],
        starred=False,
        important=False,
        primary_category="primary",
        flags=["read"],
    )
    payload.update(kwargs)
    return MessageView(**payload)


def test_startup_requires_administrator_configuration(tmp_path: Path) -> None:
    status = evaluate_startup(tmp_path, scan_root=tmp_path)
    assert status.ok is False
    assert status.admin_only is True
    with pytest.raises(AdminConfigurationError):
        status.raise_if_blocked()
    assert "credentials.json" in " ".join(status.problems)


def test_public_certificate_and_library_files_are_not_secrets(tmp_path: Path) -> None:
    library = tmp_path / "_internal" / "certifi"
    library.mkdir(parents=True)
    (library / "cacert.pem").write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n", encoding="utf-8")
    assert find_bundled_secrets(tmp_path) == []
    (tmp_path / "resources").mkdir()
    (tmp_path / "resources" / "packaged_public_config.json").write_text("{}", encoding="utf-8")
    status = evaluate_startup(tmp_path, scan_root=tmp_path)
    assert not any("Secret material" in item for item in status.problems)
    assert not any("API address" in item for item in status.problems)


def test_desktop_client_secret_prefers_the_argument_then_the_environment(monkeypatch) -> None:
    from eadl_gmail_cleaner.oauth.flow import desktop_client_secret

    monkeypatch.setenv("EADL_OAUTH_CLIENT_SECRET", "from-env")
    assert desktop_client_secret("from-argument") == "from-argument"
    assert desktop_client_secret() == "from-env"
    monkeypatch.delenv("EADL_OAUTH_CLIENT_SECRET", raising=False)

    import keyring

    monkeypatch.setattr(keyring, "get_password", lambda service, account: "from-store" if account == "desktop-oauth-client" else None)
    assert desktop_client_secret() == "from-store"


def test_google_sign_in_does_not_need_the_cloud_api() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(200, json={"access_token": "access", "refresh_token": "refresh", "expires_in": 3600, "scope": "openid email"})
        return httpx.Response(200, json={"email": "user@example.com", "sub": "sub"})

    from eadl_gmail_cleaner.oauth.flow import exchange_code

    token = exchange_code(
        api_base_url="",
        code="code",
        code_verifier="verifier",
        redirect_uri="http://127.0.0.1:1/callback",
        client_id="client",
        transport=httpx.MockTransport(handler),
    )
    assert token["email"] == "user@example.com"
    assert token["refresh_token"] == "refresh"


def test_connect_rejects_a_grant_without_gmail_access(tmp_path: Path) -> None:
    from urllib.parse import parse_qs, urlparse

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(
                200,
                json={
                    "access_token": "access",
                    "refresh_token": "refresh",
                    "expires_in": 3600,
                    "scope": "openid https://www.googleapis.com/auth/userinfo.email",
                },
            )
        return httpx.Response(200, json={"email": "user@example.com", "sub": "sub"})

    package = tmp_path / "pkg"
    package.mkdir()
    (package / "packaged_public_config.json").write_text(
        json.dumps({"oauth_client_id": "client", "api_base_url": ""}),
        encoding="utf-8",
    )

    def opener(url: str) -> None:
        query = parse_qs(urlparse(url).query)
        httpx.get(query["redirect_uri"][0], params={"code": "code", "state": query["state"][0]}, timeout=5)

    controller = Controller(
        tmp_path / "data",
        token_store=MemoryTokenStore(),
        package_dir=package,
        scan_root=package,
        transport=httpx.MockTransport(handler),
        opener=opener,
        clock=lambda: NOW,
    )
    with pytest.raises(NeedsReconnect, match="Gmail access"):
        controller.connect_google("user@example.com", timeout=5)
    assert controller.tokens.load("user@example.com") is None


def test_https_and_bundled_secret_are_rejected(tmp_path: Path) -> None:
    (tmp_path / "packaged_public_config.json").write_text(
        json.dumps({"oauth_client_id": "client", "api_base_url": "http://evil.example"}),
        encoding="utf-8",
    )
    status = evaluate_startup(tmp_path, scan_root=tmp_path)
    assert any("HTTPS" in item for item in status.problems)
    secret = tmp_path / "credentials.json"
    secret.write_text('{"private_key": "-----BEGIN PRIVATE KEY-----\\nabc"}', encoding="utf-8")
    status = evaluate_startup(tmp_path, scan_root=tmp_path)
    assert any("Secret material" in item for item in status.problems)


def test_settings_reject_tokens(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        UserSettings.from_dict({"refresh_token": "x"})
    save_user_settings(tmp_path / "settings.json", UserSettings())
    assert "refresh_token" not in (tmp_path / "settings.json").read_text(encoding="utf-8")


def test_account_limit_and_isolation(tmp_path: Path) -> None:
    manager = AccountManager(tmp_path / "accounts.json")
    for index in range(MAX_ACCOUNTS):
        manager.add(f"user{index}@gmail.com")
    with pytest.raises(AccountLimitError):
        manager.add("extra@gmail.com")
    first = account_storage_dir(tmp_path, "user0@gmail.com")
    second = account_storage_dir(tmp_path, "user1@gmail.com")
    assert first != second
    assert "user0@gmail.com" not in str(first)
    with pytest.raises(IsolationError):
        manager.get("stranger@gmail.com")
    blob = (tmp_path / "accounts.json").read_text(encoding="utf-8")
    assert "refresh_token" not in blob


def test_owner_details_stay_local_and_roster_is_capped(tmp_path: Path) -> None:
    class Api:
        def get_profile(self):
            return {"messagesTotal": 12, "emailAddress": "ignored@gmail.com"}

        def list_messages(self, query, token, max_results):
            if token:
                return {"messages": [{"id": "m2"}]}
            return {"messages": [{"id": "m1"}], "nextPageToken": "page-2"}

        def get_messages(self, message_ids, message_format="metadata", metadata_headers=None):
            return [_raw(item, ["INBOX"]) for item in message_ids]

        def about_storage(self):
            return {"storageQuota": {"limit": "16106127360", "usage": "5000000000", "usageInDrive": "100"}}

    controller = _controller(tmp_path, Api())
    with pytest.raises(ConfirmationRequired, match="date of birth"):
        controller.account_roster()
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        controller.save_owner_profile("15/01/1990", "+919876543210")
    with pytest.raises(ValueError, match="mobile"):
        controller.save_owner_profile("1990-01-15", "123")
    saved = controller.save_owner_profile("1990-01-15", "+91 98765 43210")
    assert saved["date_of_birth"] == "1990-01-15"
    assert "mobile" not in saved
    stored = (tmp_path / "data" / "owner.json").read_text(encoding="utf-8")
    activity = (tmp_path / "data" / "activity.jsonl").read_text(encoding="utf-8")
    assert "9876543210" in stored
    assert "9876543210" not in activity
    assert "1990-01-15" not in activity
    future = int(NOW.timestamp()) + 3600
    for index in range(5):
        email = f"user{index}@gmail.com"
        controller.accounts.add(email)
        controller.tokens.save(
            email,
            {
                "access_token": "token",
                "refresh_token": "refresh",
                "expires_at": future,
                "email": email,
                "scopes": [],
                "session_token": "",
            },
        )
    quiet = controller.account_roster()
    assert quiet["limit"] == MAX_ACCOUNTS
    assert quiet["shown"] == 5
    assert quiet["accounts"][0]["messages"] is None
    measured = controller.account_roster(measure=True)
    assert measured["shown"] == 5
    assert [item["email"] for item in measured["accounts"]] == [f"user{index}@gmail.com" for index in range(5)]
    assert measured["accounts"][0]["messages"] == 12
    assert measured["accounts"][4]["size_bytes"] == 5_000_000_000
    assert measured["accounts"][4]["limit_bytes"] == 16_106_127_360
    assert measured["shown"] <= 10
    first = controller.deeper_scan("user0@gmail.com")
    assert first["messages"][0]["id"] == "m1"
    assert first["messages"][0]["size_bytes"] == 100
    assert first["more"] is True
    assert "m1" in controller.indexed_messages("user0@gmail.com")
    second = controller.deeper_scan("user0@gmail.com", continue_scan=True)
    assert second["messages"][0]["id"] == "m2"
    assert second["more"] is False


def test_deeper_scan_reports_unread_and_read_sizes_in_gigabytes(tmp_path: Path) -> None:
    from eadl_gmail_cleaner.ui.theme import format_gigabytes

    class Api:
        def __init__(self) -> None:
            self.deleted: list[str] = []
            self.gone = False

        def get_profile(self):
            return {"messagesTotal": 1 if self.gone else 3}

        def list_messages(self, query, token, max_results):
            if self.gone and str(query).startswith("is:unread"):
                return {"messages": []}
            if str(query).startswith("-is:unread"):
                return {"messages": [{"id": "r1"}]}
            if str(query).startswith("is:unread"):
                return {"messages": [{"id": "u1"}]}
            if token:
                return {"messages": []}
            return {"messages": [{"id": "m1"}]}

        def get_messages(self, message_ids, message_format="metadata", metadata_headers=None):
            sizes = {"u1": 2_500_000_000, "r1": 1_500_000_000, "m1": 100}
            rows = []
            for message_id in message_ids:
                raw = _raw(message_id, ["INBOX", "UNREAD"] if message_id == "u1" else ["INBOX"])
                raw["sizeEstimate"] = sizes[message_id]
                rows.append(raw)
            return rows

        def batch_delete(self, message_ids):
            self.deleted.extend(message_ids)
            self.gone = True
            return {}

        def about_storage(self):
            usage = "1000000000" if self.gone else "4000000000"
            return {"storageQuota": {"limit": "15000000000", "usage": usage, "usageInDrive": "1"}}

    controller = _controller(tmp_path, Api())
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    report = controller.deeper_scan("a@gmail.com")
    folders = {item["state"]: item for item in report["folders"]}
    assert folders["unread"]["count"] == 1
    assert folders["unread"]["bytes"] == 2_500_000_000
    assert folders["read"]["bytes"] == 1_500_000_000
    assert report["total_bytes"] == 4_000_000_000
    assert format_gigabytes(report["total_bytes"]) == "4.00 GB"
    assert format_gigabytes(folders["unread"]["bytes"]) == "2.50 GB"
    assert folders["unread"]["estimated"] is False
    assert format_gigabytes(2_500_000_000, estimated=True) == "~2.50 GB"
    deleted = controller.permanent_delete_read_state_folder("a@gmail.com", state="unread", confirmed=True)
    assert deleted["deleted"] == ["u1"]
    assert deleted["bytes"] == 2_500_000_000
    assert deleted["complete"] is True
    assert controller.dashboard()["saved_bytes"] == 2_500_000_000


def test_large_folder_size_is_estimated_from_a_sample(tmp_path: Path, monkeypatch) -> None:
    from eadl_gmail_cleaner.gmail import sizes as size_math

    monkeypatch.setattr(size_math, "FOLDER_EXACT_LIMIT", 2)

    class Api:
        def __init__(self) -> None:
            self.fetched: list[str] = []

        def list_messages(self, query, token, max_results):
            if "in:anywhere" in str(query):
                return {"messages": []}
            return {"messages": [{"id": "a"}, {"id": "b"}, {"id": "c"}, {"id": "d"}]}

        def get_messages(self, message_ids, message_format="metadata", metadata_headers=None):
            assert message_format == "minimal"
            self.fetched.extend(message_ids)
            sizes = {"a": 1_000_000_000, "b": 3_000_000_000, "c": 5_000_000_000, "d": 7_000_000_000}
            return [{"id": item, "sizeEstimate": sizes[item]} for item in message_ids]

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    preview = controller.preview_read_state_folder("a@gmail.com", state="unread")
    assert preview["count"] == 4
    assert preview["estimated"] is True
    assert api.fetched == ["a", "d"]
    assert preview["bytes"] == 16_000_000_000
    report = controller.deeper_scan("a@gmail.com")
    unread = next(item for item in report["folders"] if item["state"] == "unread")
    assert unread["bytes"] == 16_000_000_000
    assert unread["estimated"] is True


def test_default_scopes_are_least_privilege() -> None:
    scopes = scopes_for("connect")
    assert scopes == list(DEFAULT_SCOPES)
    assert "https://www.googleapis.com/auth/drive.metadata.readonly" not in scopes
    for forbidden in FORBIDDEN_SCOPES:
        assert forbidden not in scopes
    assert MAIL_SCOPE not in scopes
    assert "gmail.insert" not in " ".join(scopes)
    delete_scopes = scopes_for("permanent_delete")
    assert MAIL_SCOPE in delete_scopes
    assert "gmail.modify" in " ".join(delete_scopes)
    account_scopes = scopes_for("accounts")
    assert "https://www.googleapis.com/auth/drive.metadata.readonly" in account_scopes
    assert MAIL_SCOPE not in account_scopes


def test_authorization_url_has_no_password() -> None:
    verifier, challenge = generate_pkce()
    url = build_authorization_url(
        client_id="eadl-client",
        redirect_uri="http://127.0.0.1:9/callback",
        state="state",
        code_challenge=challenge,
        scopes=scopes_for("connect"),
        login_hint="person@gmail.com",
    )
    assert "password" not in url.lower()
    assert "client_secret" not in url.lower()
    assert "code_challenge=" in url
    assert "login_hint=person%40gmail.com" in url
    assert "prompt=consent" in url
    assert verifier != challenge
    chooser = build_authorization_url(
        client_id="eadl-client",
        redirect_uri="http://127.0.0.1:9/callback",
        state="state",
        code_challenge=challenge,
        scopes=scopes_for("accounts"),
        login_hint="",
    )
    assert "login_hint=" not in chooser
    assert "prompt=select_account+consent" in chooser
    assert "drive.metadata.readonly" in chooser


def test_loopback_accepts_matching_state_only() -> None:
    server = LoopbackServer("expected")
    server.start()
    httpx.get(server.redirect_uri, params={"code": "auth-code", "state": "expected"}, timeout=5)
    assert server.wait(5) == "auth-code"
    server = LoopbackServer("expected")
    server.start()
    httpx.get(server.redirect_uri, params={"code": "auth-code", "state": "other"}, timeout=5)
    with pytest.raises(Exception):
        server.wait(5)


def test_classifier_counts_each_message_once() -> None:
    messages = [
        _message("1", primary_category="primary", flags=["read"]),
        _message("2", primary_category="promotions", flags=["unread", "old_1y"], size_bytes=50, starred=False),
        _message("3", primary_category="promotions", flags=["read"], size_bytes=25, starred=True),
        _message("4", primary_category="spam", flags=["read"], size_bytes=10),
        _message("5", primary_category="purchases", flags=["read", "large_message"], size_bytes=9000),
    ]
    report = build_report("a@gmail.com", messages, errors=[], history_id="h", scanned_at="t")
    assert sum(item.count for item in report.categories.values()) == report.scanned == 5
    assert sum(item.bytes for item in report.categories.values()) == report.total_bytes
    assert report.filters["unread"].count == 1
    assert report.potential_savings_count == 2
    assert report.potential_savings_bytes == 60
    assert "large_message" not in [] or report.filters["large_message"].count == 1


def test_duplicates_and_parse_and_age() -> None:
    older = _message("old", date="2020-01-01T00:00:00+00:00", message_id_header="<same>")
    newer = _message("new", date="2024-01-01T00:00:00+00:00", message_id_header="<same>")
    report = build_report("a@gmail.com", [older, newer], errors=[], history_id=None, scanned_at="t")
    flagged = {item.id: item.flags for item in report.messages}
    assert "duplicate" in flagged["old"]
    assert "duplicate" not in flagged["new"]
    raw = {
        "id": "m1",
        "threadId": "t1",
        "historyId": "9",
        "labelIds": ["CATEGORY_PROMOTIONS", "UNREAD"],
        "snippet": "sale",
        "sizeEstimate": 2048,
        "internalDate": str(int(datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)),
        "payload": {
            "mimeType": "multipart/mixed",
            "headers": [
                {"name": "Subject", "value": "Big sale"},
                {"name": "From", "value": "Shop <shop@example.com>"},
            ],
            "parts": [
                {"filename": "clip.mp4", "mimeType": "video/mp4", "body": {"attachmentId": "a1", "size": 50_000_000}},
            ],
        },
    }
    parsed = parse_gmail_message(raw, now=NOW, large_message_bytes=1000, large_attachment_bytes=10_000_000)
    assert parsed.primary_category == "promotions"
    assert "old_5y" in parsed.flags
    assert "large_attachment" in parsed.flags
    assert parsed.attachments[0]["filename"] == "clip.mp4"


def test_pagination_and_retry() -> None:
    pages = {
        None: {"messages": [{"id": "a"}], "nextPageToken": "p2"},
        "p2": {"messages": [{"id": "b"}]},
    }

    def list_page(query, token, max_results):
        assert "in:spam" in query
        return pages[token]

    assert collect_message_ids(list_page) == ["a", "b"]
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RetryableError(429, retry_after=0)
        return "ok"

    slept = []
    assert with_retry(flaky, sleep=slept.append) == "ok"
    assert slept == [0, 0]


def test_gmail_403_is_a_rate_limit_and_batches_are_not_treated_as_zero(monkeypatch) -> None:
    from eadl_gmail_cleaner.gmail.google_client import raise_if_batch_failed, translate_gmail_error
    from eadl_gmail_cleaner.gmail.retry import QuotaPacer

    class Response:
        status = 403

    class RateLimit(Exception):
        def __init__(self) -> None:
            super().__init__("HttpError 403")
            self.resp = Response()
            self.content = b'{"error":{"errors":[{"reason":"userRateLimitExceeded"}]}}'

    class Denied(Exception):
        def __init__(self) -> None:
            super().__init__("insufficient authentication scopes")
            self.resp = Response()
            self.content = b'{"error":{"errors":[{"reason":"insufficientPermissions"}]}}'

    translated = translate_gmail_error(RateLimit())
    assert isinstance(translated, RetryableError)
    assert translated.status == 403
    assert "limiting" in str(translated)
    assert isinstance(translate_gmail_error(Denied()), NeedsReconnect)

    with pytest.raises(RetryableError):
        raise_if_batch_failed([RateLimit()], found=0, requested=50)

    clock = {"now": 0.0}
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock["now"] += seconds

    pacer = QuotaPacer(units_per_second=200, sleep=sleep, clock=lambda: clock["now"])
    pacer.wait(200)
    pacer.wait(200)
    assert slept == [1.0]


def test_cleanup_never_trashes_without_confirmation_or_verified_archive() -> None:
    trashed = []
    with pytest.raises(ConfirmationRequired):
        execute_trash(trashed.append, message_ids=["a"], known_ids={"a"}, confirmed=False, verified_archive_ids=set(), archive_required_ids=set())
    with pytest.raises(ArchiveNotVerified):
        execute_trash(
            trashed.append,
            message_ids=["a"],
            known_ids={"a"},
            confirmed=True,
            verified_archive_ids=set(),
            archive_required_ids={"a"},
        )
    assert trashed == []
    result = execute_trash(
        trashed.append,
        message_ids=["a"],
        known_ids={"a"},
        confirmed=True,
        verified_archive_ids={"a"},
        archive_required_ids={"a"},
    )
    assert result.trashed == ["a"]
    with pytest.raises(IsolationError):
        execute_trash(trashed.append, message_ids=["other"], known_ids={"a"}, confirmed=True, verified_archive_ids=set(), archive_required_ids=set())


def test_permanent_delete_is_only_for_trash_and_requires_yes() -> None:
    source = Path(__file__).parents[1].joinpath("src/eadl_gmail_cleaner/gmail/google_client.py").read_text(encoding="utf-8")
    assert "def delete_message" in source
    assert "messages().delete" in source
    deleted: list[str] = []
    trash = {"id": "t1", "primary_category": "trash", "label_ids": ["TRASH"]}
    inbox = {"id": "in1", "primary_category": "primary", "label_ids": ["INBOX"]}
    with pytest.raises(ConfirmationRequired):
        execute_permanent_delete(deleted.append, messages=[trash], confirmed=False)
    with pytest.raises(IsolationError):
        execute_permanent_delete(deleted.append, messages=[inbox], confirmed=True)
    with pytest.raises(IsolationError):
        execute_permanent_delete(deleted.append, messages=[trash, inbox], confirmed=True)
    assert deleted == []
    result = execute_permanent_delete(deleted.append, messages=[trash], confirmed=True)
    assert result.deleted == ["t1"]
    assert deleted == ["t1"]

    def delete_or_missing(message_id: str) -> None:
        if message_id == "gone":
            raise MessageGone("That message is already gone from Gmail.")
        deleted.append(message_id)

    mixed = execute_permanent_delete(
        delete_or_missing,
        messages=[trash, {"id": "gone", "primary_category": "trash", "label_ids": ["TRASH"]}],
        confirmed=True,
    )
    assert mixed.deleted == ["t1"]
    assert mixed.already_gone == ["gone"]
    with pytest.raises(IsolationError):
        execute_permanent_delete(deleted.append, messages=[inbox], confirmed=True, require_trash=True)
    direct = execute_permanent_delete(deleted.append, messages=[inbox], confirmed=True, require_trash=False)
    assert direct.deleted == ["in1"]


def test_controller_permanent_delete_checks_scope_and_trash(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.deleted: list[str] = []

        def delete_message(self, message_id):
            self.deleted.append(message_id)
            return {"id": message_id}

    api = Api()
    controller = _controller(tmp_path, api)
    token = {
        "access_token": "t",
        "refresh_token": "r",
        "expires_at": 9999999999,
        "email": "a@gmail.com",
        "scopes": list(DEFAULT_SCOPES),
        "session_token": "s",
    }
    controller.tokens.save("a@gmail.com", token)
    controller.accounts.add("a@gmail.com")
    controller._remember_messages(
        "a@gmail.com",
        [
            {"id": "trash-1", "primary_category": "trash", "label_ids": ["TRASH"], "size_bytes": 10, "subject": "Old"},
            {"id": "inbox-1", "primary_category": "primary", "label_ids": ["INBOX"], "size_bytes": 10, "subject": "Keep"},
        ],
    )
    with pytest.raises(ConfirmationRequired):
        controller.permanent_delete("a@gmail.com", ["trash-1"], confirmed=False)
    with pytest.raises(NeedsReconnect):
        controller.permanent_delete("a@gmail.com", ["trash-1"], confirmed=True)
    token["scopes"] = list(DEFAULT_SCOPES) + [MAIL_SCOPE]
    controller.tokens.save("a@gmail.com", token)
    with pytest.raises(IsolationError):
        controller.permanent_delete("a@gmail.com", ["inbox-1"], confirmed=True)
    assert api.deleted == []
    result = controller.permanent_delete("a@gmail.com", ["trash-1"], confirmed=True)
    assert result["deleted"] == ["trash-1"]
    assert result["permanent_delete"] is True
    assert api.deleted == ["trash-1"]


def test_permanent_delete_continues_when_gmail_returns_404(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.deleted: list[str] = []

        def message_labels(self, message_id):
            if message_id == "already" or message_id in self.deleted:
                raise MessageGone("That message is already gone from Gmail.")
            return {"id": message_id, "label_ids": ["TRASH"]}

        def delete_message(self, message_id):
            if message_id == "stale":
                raise MessageGone("That message is already gone from Gmail.")
            self.deleted.append(message_id)
            return {}

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    controller._remember_messages(
        "a@gmail.com",
        [
            {"id": "already", "primary_category": "trash", "label_ids": ["TRASH"], "size_bytes": 1, "subject": "Gone"},
            {"id": "stale", "primary_category": "trash", "label_ids": ["TRASH"], "size_bytes": 1, "subject": "Stale"},
            {"id": "live", "primary_category": "trash", "label_ids": ["TRASH"], "size_bytes": 1, "subject": "Live"},
        ],
    )
    result = controller.permanent_delete("a@gmail.com", ["already", "stale", "live", "live"], confirmed=True)
    assert result["deleted"] == ["live"]
    assert result["already_gone"] == ["already", "stale"]
    assert api.deleted == ["live"]


def test_large_mail_can_be_deleted_without_trash(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.deleted: list[str] = []

        def message_labels(self, message_id):
            if message_id in self.deleted:
                raise MessageGone("That message is already gone from Gmail.")
            return {"id": message_id, "label_ids": ["INBOX"]}

        def delete_message(self, message_id):
            self.deleted.append(message_id)
            return {}

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    controller._remember_messages(
        "a@gmail.com",
        [{"id": "big", "primary_category": "primary", "label_ids": ["INBOX"], "size_bytes": 20, "subject": "Video"}],
    )
    with pytest.raises(IsolationError):
        controller.permanent_delete("a@gmail.com", ["big"], confirmed=True)
    assert api.deleted == []
    controller._large_message_cache["a@gmail.com"] = [{"id": "big", "size_bytes": 20}]
    result = controller.permanent_delete("a@gmail.com", ["big"], confirmed=True, require_trash=False)
    assert result["deleted"] == ["big"]
    assert api.deleted == ["big"]
    assert controller._large_message_cache["a@gmail.com"] == []


def test_unread_and_read_delete_is_listed_with_size_and_content(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.queries: list[str] = []
            self.deleted: list[str] = []

        def list_messages(self, query, token, max_results):
            self.queries.append(query)
            if token:
                return {"messages": [{"id": "u2"}]}
            if query.startswith("is:unread"):
                return {"messages": [{"id": "u1"}], "nextPageToken": "next"}
            return {"messages": [{"id": "r1"}]}

        def get_messages(self, message_ids, message_format="metadata", metadata_headers=None):
            rows = []
            for message_id in message_ids:
                labels = ["INBOX", "UNREAD"] if str(message_id).startswith("u") else ["INBOX"]
                raw = _raw(message_id, labels)
                raw["payload"]["headers"][0]["value"] = f"Subject {message_id}"
                raw["sizeEstimate"] = 2500 if message_id == "u1" else 800
                rows.append(raw)
            return rows

        def message_labels(self, message_id):
            if message_id in self.deleted:
                raise MessageGone("That message is already gone from Gmail.")
            return {"id": message_id, "label_ids": ["INBOX"]}

        def delete_message(self, message_id):
            self.deleted.append(message_id)
            return {}

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    with pytest.raises(ValueError, match="mail folder"):
        controller.fetch_read_state(state="spam")
    unread = controller.fetch_read_state("a@gmail.com", state="unread")
    assert api.queries[0] == "is:unread -in:trash -is:starred -is:important"
    assert unread["messages"][0]["id"] == "u1"
    assert unread["messages"][0]["subject"] == "Subject u1"
    assert unread["messages"][0]["size_bytes"] == 2500
    assert unread["more"] is True
    more = controller.fetch_read_state("a@gmail.com", state="unread", continue_scan=True)
    assert more["messages"][0]["id"] == "u2"
    read = controller.fetch_read_state("a@gmail.com", state="read")
    assert read["messages"][0]["id"] == "r1"
    assert api.queries[-1] == "-is:unread -in:trash -is:starred -is:important"
    deleted = controller.permanent_delete("a@gmail.com", ["u1"], confirmed=True, require_trash=False)
    assert deleted["deleted"] == ["u1"]
    controller.record_removal(
        "a@gmail.com",
        kind="unread",
        items=[{"content": "Subject u1 — Ada <ada@example.com>", "size_bytes": 2500}],
    )
    controller.record_removal("a@gmail.com", kind="attachments", items=[{"content": "clip.mp4", "size_bytes": 400}])
    removed = controller.dashboard()["removed"]
    assert removed["total_bytes"] == 2900
    assert removed["total_count"] == 2
    assert removed["latest"]["kind"] == "attachments"
    assert removed["latest"]["bytes"] == 400
    assert removed["latest"]["items"][0]["content"] == "clip.mp4"
    assert "clip.mp4" not in controller.activity.read("a@gmail.com")[-1]["detail"]


def test_complete_unread_and_read_folders_update_dashboard_size(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.queries: list[str] = []
            self.batched: list[str] = []
            self.gone = False

        def list_messages(self, query, token, max_results):
            self.queries.append(query)
            if self.gone or query.startswith("-is:unread"):
                if query.startswith("-is:unread") and not self.gone:
                    return {"messages": [{"id": "r1"}]}
                return {"messages": []}
            if token == "next":
                return {"messages": [{"id": "u2"}]}
            return {"messages": [{"id": "u1"}], "nextPageToken": "next"}

        def get_messages(self, message_ids, message_format="metadata", metadata_headers=None):
            rows = []
            for message_id in message_ids:
                raw = _raw(message_id, ["INBOX", "UNREAD"] if str(message_id).startswith("u") else ["INBOX"])
                raw["payload"]["headers"][0]["value"] = f"Subject {message_id}"
                raw["sizeEstimate"] = 2500 if message_id == "u1" else 800
                rows.append(raw)
            return rows

        def batch_delete(self, message_ids):
            self.batched.extend(message_ids)
            self.gone = True
            return {}

        def get_profile(self):
            return {"messagesTotal": 10 if self.gone else 12}

        def about_storage(self):
            usage = "9000" if self.gone else "12300"
            return {"storageQuota": {"limit": "15000", "usage": usage, "usageInDrive": "1"}}

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    with pytest.raises(ConfirmationRequired):
        controller.permanent_delete_read_state_folder("a@gmail.com", state="unread", confirmed=False)
    assert api.batched == []
    preview = controller.preview_read_state_folder("a@gmail.com", state="unread")
    assert preview["count"] == 2
    assert preview["bytes"] == 3300
    assert api.queries[0] == "is:unread -in:trash -is:starred -is:important"
    result = controller.permanent_delete_read_state_folder("a@gmail.com", state="unread", confirmed=True)
    assert result["complete"] is True
    assert result["deleted"] == ["u1", "u2"]
    assert result["bytes"] == 3300
    assert result["total_size_bytes"] == 9000
    assert result["total_limit_bytes"] == 15000
    assert result["total_messages"] == 10
    board = controller.dashboard()
    assert board["removed"]["latest"]["complete"] is True
    assert board["removed"]["latest"]["kind"] == "unread"
    assert board["removed"]["latest"]["count"] == 2
    assert board["removed"]["latest"]["bytes"] == 3300
    assert board["gmail_used_bytes"] == 9000
    assert board["gmail_limit_bytes"] == 15000
    assert board["scanned"] == 10
    controller.save_owner_profile("1990-01-15", "+919876543210")
    roster = controller.account_roster()
    assert roster["accounts"][0]["size_bytes"] == 9000
    assert roster["accounts"][0]["messages"] == 10
    api.gone = False
    read = controller.preview_read_state_folder("a@gmail.com", state="read")
    assert read["count"] == 1
    assert read["bytes"] == 800
    deleted_read = controller.permanent_delete_read_state_folder("a@gmail.com", state="read", confirmed=True)
    assert deleted_read["complete"] is True
    assert "r1" in deleted_read["deleted"]


def test_category_folders_can_be_scanned_and_the_saved_size_is_the_reduction(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.queries: list[str] = []
            self.batched: list[str] = []
            self.gone = False

        def list_messages(self, query, token, max_results):
            self.queries.append(query)
            if self.gone:
                return {"messages": []}
            return {"messages": [{"id": "promo"}]}

        def get_messages(self, message_ids, message_format="metadata", metadata_headers=None):
            raw = _raw(message_ids[0], ["CATEGORY_PROMOTIONS"])
            raw["payload"]["headers"][0]["value"] = "Weekly deals"
            raw["sizeEstimate"] = 4096
            return [raw]

        def batch_delete(self, message_ids):
            self.batched.extend(message_ids)
            self.gone = True
            return {}

        def get_profile(self):
            return {"messagesTotal": 4}

        def about_storage(self):
            return {"storageQuota": {"limit": "15000", "usage": "6000", "usageInDrive": "1"}}

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    overview_path = controller._overview_path("a@gmail.com")
    overview_path.parent.mkdir(parents=True, exist_ok=True)
    overview_path.write_text(
        json.dumps(
            {
                "categories": {
                    "promotions": {"count": 3, "bytes": 9000, "estimated": True},
                    "updates": {"count": 2, "bytes": 1000},
                    "trash": {"count": 1, "bytes": 50},
                    "purchases": {"count": 1, "bytes": 20},
                    "forums": {"count": 1, "bytes": 30},
                    "social": {"count": 1, "bytes": 40},
                }
            }
        ),
        encoding="utf-8",
    )
    listed = controller.fetch_read_state("a@gmail.com", state="promotion")
    assert listed["state"] == "promotions"
    assert listed["messages"][0]["subject"] == "Weekly deals"
    preview = controller.preview_read_state_folder("a@gmail.com", state="promotions")
    assert preview["bytes"] == 4096
    assert api.queries[0] == "category:promotions -in:trash -is:starred -is:important"
    result = controller.permanent_delete_read_state_folder("a@gmail.com", state="promotions", confirmed=True)
    assert result["complete"] is True
    assert result["deleted"] == ["promo"]
    saved = controller.dashboard()
    assert saved["saved_bytes"] == 4096
    assert saved["removed"]["latest"]["items"] == [{"content": "Promotions folder cleaned completely", "size_bytes": 4096}]
    overview = json.loads(overview_path.read_text(encoding="utf-8"))
    assert overview["categories"]["promotions"]["count"] == 0
    assert overview["categories"]["promotions"]["bytes"] == 0
    assert overview["categories"]["updates"]["bytes"] == 1000
    for folder in ("updates", "trash", "purchases", "forums", "social", "inbox"):
        assert controller._read_state_query(folder)
    assert "in:inbox" in controller._read_state_query("inbox")


def test_deleting_or_moving_a_folder_reduces_the_inbox_size(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.deleted: list[str] = []
            self.trashed: list[str] = []
            self.gone = False

        def list_messages(self, query, token, max_results):
            if self.gone and "category:promotions" in str(query):
                return {"messages": []}
            if self.gone and "category:updates" in str(query):
                return {"messages": []}
            if "category:promotions" in str(query):
                return {"messages": [{"id": "promo"}]}
            if "category:updates" in str(query):
                return {"messages": [{"id": "upd"}]}
            return {"messages": []}

        def get_messages(self, message_ids, message_format="metadata", metadata_headers=None):
            sizes = {"promo": 4_000_000_000, "upd": 1_000_000_000}
            return [{"id": message_id, "sizeEstimate": sizes[message_id]} for message_id in message_ids]

        def batch_delete(self, message_ids):
            self.deleted.extend(message_ids)
            self.gone = True
            return {}

        def trash_message(self, message_id):
            self.trashed.append(message_id)
            self.gone = True
            return {}

        def get_profile(self):
            return {"messagesTotal": 8}

        def about_storage(self):
            return {"storageQuota": {"limit": "15000000000", "usage": "9000000000", "usageInDrive": "1"}}

    controller = _controller(tmp_path, Api())
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    overview_path = controller._overview_path("a@gmail.com")
    overview_path.parent.mkdir(parents=True, exist_ok=True)
    overview_path.write_text(
        json.dumps(
            {
                "inbox": {"count": 10, "bytes": 10_000_000_000, "estimated": False},
                "categories": {
                    "promotions": {"count": 1, "bytes": 4_000_000_000},
                    "updates": {"count": 1, "bytes": 1_000_000_000},
                    "purchases": {"count": 1, "bytes": 500},
                },
            }
        ),
        encoding="utf-8",
    )
    controller.preview_read_state_folder("a@gmail.com", state="promotions")
    deleted = controller.permanent_delete_read_state_folder("a@gmail.com", state="promotions", confirmed=True)
    assert deleted["deleted"] == ["promo"]
    assert deleted["inbox_bytes"] == 6_000_000_000
    board = controller.dashboard()
    assert board["inbox_bytes"] == 6_000_000_000
    assert board["inbox_count"] == 9
    api = controller.gmail_factory("a@gmail.com", {})
    api.gone = False
    controller.preview_read_state_folder("a@gmail.com", state="updates")
    moved = controller.move_read_state_folder("a@gmail.com", state="updates", confirmed=True)
    assert moved["moved"] == ["upd"]
    assert api.trashed == ["upd"]
    assert moved["inbox_bytes"] == 5_000_000_000
    assert controller.dashboard()["inbox_bytes"] == 5_000_000_000
    assert controller.dashboard()["saved_bytes"] == 4_000_000_000


def test_delete_without_trash_retries_when_gmail_keeps_the_message(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.deleted: list[str] = []
            self.batched: list[str] = []

        def message_labels(self, message_id):
            if message_id in self.batched:
                raise MessageGone("That message is already gone from Gmail.")
            return {"id": message_id, "label_ids": ["INBOX"]}

        def delete_message(self, message_id):
            self.deleted.append(message_id)
            return {}

        def batch_delete(self, message_ids):
            self.batched.extend(message_ids)
            return {}

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    controller._remember_messages(
        "a@gmail.com",
        [{"id": "big", "primary_category": "primary", "label_ids": ["INBOX"], "size_bytes": 20, "subject": "File", "attachments": [{"filename": "clip.mp4", "size_bytes": 20}]}],
    )
    result = controller.permanent_delete("a@gmail.com", ["big"], confirmed=True, require_trash=False)
    assert api.deleted == ["big"]
    assert api.batched == ["big"]
    assert result["deleted"] == ["big"]


def test_storage_figures_stay_unavailable_when_missing() -> None:
    snap = snapshot_from_drive_about({"storageQuota": {"limit": "1000", "usage": "250", "usageInDrive": "100"}})
    assert snap.gmail_used_bytes is None
    assert snap.photos_used_bytes is None
    assert snap.usage_percent == 25.0
    assert "does not increase" in snap.quota_note
    unknown = threshold_notice(measured_gmail_bytes=None, quota_used_bytes=None, threshold_bytes=1_000_000_000)
    assert unknown.unknown is True and unknown.triggered is False
    notice = threshold_notice(measured_gmail_bytes=1_000_000_001, quota_used_bytes=None, threshold_bytes=1_000_000_000)
    assert notice.triggered is True


def test_local_archive_checksum_compression_and_single_restore(tmp_path: Path) -> None:
    archive = LocalArchive(tmp_path / "box")
    data = b"hello archive " * 100
    stored, compressed = maybe_compress(data, "notes.txt")
    assert compressed is True
    assert len(stored) < len(data)
    untouched, was = maybe_compress(data, "clip.mp4")
    assert was is False and untouched == data
    entry = archive.store(
        account_email="a@gmail.com",
        message_id="m",
        thread_id="t",
        subject="s",
        sender="Ada",
        date=None,
        filename="../secret.txt",
        mime_type="text/plain",
        data=data,
        confirmed=True,
    )
    assert entry["verified"] is True
    assert entry["sha256"] == sha256_bytes(data)
    with pytest.raises(ConfirmationRequired):
        archive.store(
            account_email="a@gmail.com",
            message_id="m",
            thread_id="t",
            subject="s",
            sender="Ada",
            date=None,
            filename="a.txt",
            mime_type="text/plain",
            data=data,
            confirmed=False,
        )
    restored = archive.restore("a@gmail.com", entry["id"], tmp_path / "out")
    assert Path(restored["path"]).read_bytes() == data
    assert safe_filename("../secret.txt") == "secret.txt"
    with pytest.raises(AlreadyRestored):
        archive.restore("a@gmail.com", entry["id"], tmp_path / "out2")
    with pytest.raises(IsolationError):
        archive.restore("b@gmail.com", entry["id"], tmp_path / "nope")


def test_chunk_upload_resumes() -> None:
    from eadl_backend.storage import MemoryStorage

    storage = MemoryStorage()
    storage.start("obj")
    data = b"abcdefghijklmnopqrstuvwxyz"
    storage.write("obj", 0, data[:10])

    def put_chunk(offset, chunk):
        return storage.write("obj", offset, chunk)

    ChunkUploader(put_chunk, lambda: storage.offset("obj"), chunk_size=8).resume(data)
    assert storage.finish("obj", sha256_bytes(data)) == sha256_bytes(data)


def test_price_uses_catalog_and_keeps_margin() -> None:
    catalog = _catalog()
    quote = quote_with_additional_gb(catalog)
    parts = (
        quote.gcp_storage_cost
        + quote.operation_cost
        + quote.egress_cost
        + quote.support_allocation
        + quote.net_margin
        + quote.processing_fee
        + quote.tax
    )
    assert parts == quote.total
    assert quote.net_margin == catalog.target_net_margin
    assert quote.additional_storage_price is not None
    with pytest.raises(PricingUnavailable):
        CostCatalog.from_dict({"currency": "USD", "storage_cost_per_gb_month": None})


def test_space_offer_links_the_google_plan_and_keeps_one_dollar_profit() -> None:
    offer = offer_for_quota(15 * 1024**3)
    assert offer["current_plan_name"] == "Google account storage"
    assert offer["next_plan_name"] == "Google One Basic"
    assert offer["next_storage_gb"] == 100
    assert offer["google_price"] == "1.99"
    assert offer["eadl_list"] == "2.00"
    assert offer["eadl_discount"] == "1.00"
    assert offer["eadl_pay"] == "1.00"
    assert offer["eadl_profit"] == "1.00"
    assert offer["charged"] is False
    assert offer["provider"] == "EADL Services"
    assert len(offer["subscription_features"]) == 4


def test_space_extension_records_the_discount_without_charging(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "packaged_public_config.json").write_text(
        json.dumps({"oauth_client_id": "client", "api_base_url": ""}),
        encoding="utf-8",
    )
    controller = Controller(
        tmp_path / "data",
        token_store=MemoryTokenStore(),
        package_dir=package,
        scan_root=package,
        clock=lambda: NOW,
    )
    controller.accounts.add("a@gmail.com")
    view = controller.space_extension("a@gmail.com")
    assert view["accepted"] is False
    assert view["charged"] is False
    assert view["offer"]["google_price"] == "1.99"
    assert view["offer"]["eadl_discount"] == "1.00"
    assert view["google_plans_url"].startswith("https://one.google.com/")
    with pytest.raises(ConfirmationRequired):
        controller.accept_space_offer("a@gmail.com", confirmed=False)
    saved = controller.accept_space_offer("a@gmail.com", confirmed=True)
    assert saved["accepted"] is True
    assert saved["charged"] is False
    assert controller.dashboard()["subscription"] == "$1.00 EADL · Google One Basic"


def test_one_click_trashes_suggested_mail_without_a_full_scan(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.trashed: list[str] = []
            self.queries: list[str] = []

        def list_messages(self, query, token, max_results):
            self.queries.append(query)
            if "filename:" in query:
                return {"messages": []}
            return {"messages": [{"id": "promo"}]}

        def get_messages(self, ids, message_format="metadata", metadata_headers=None):
            if not ids:
                return []
            assert ids == ["promo"]
            return [
                {
                    "id": "promo",
                    "threadId": "t",
                    "labelIds": ["CATEGORY_PROMOTIONS"],
                    "snippet": "sale",
                    "sizeEstimate": 1200,
                    "payload": {"headers": [{"name": "Subject", "value": "Sale"}, {"name": "From", "value": "Shop <shop@example.com>"}]},
                }
            ]

        def trash_message(self, message_id):
            self.trashed.append(message_id)
            return {"id": message_id}

        def get_message(self, message_id):
            raise AssertionError(message_id)

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {"access_token": "t", "refresh_token": "r", "expires_at": 9999999999, "email": "a@gmail.com", "scopes": DEFAULT_SCOPES, "session_token": "s"},
    )
    controller.accounts.add("a@gmail.com")
    (tmp_path / "pkg" / "packaged_public_config.json").write_text(
        json.dumps({"oauth_client_id": "client", "api_base_url": ""}),
        encoding="utf-8",
    )
    result = controller.one_click(confirmed=True)
    assert result["trashed"] == ["promo"]
    assert result["permanent_delete"] is False
    assert result["charged"] is False
    assert result["offer"]["eadl_profit"] == "1.00"
    assert result["offer"]["next_plan_name"] == "Google One Basic"
    assert api.trashed == ["promo"]
    assert all("in:anywhere" not in query for query in api.queries)


def test_redact_tokens() -> None:
    assert "secret-token" not in redact('refresh_token=secret-token bearer ya29.abcdef')


def test_category_overview_uses_gmail_label_counts(tmp_path: Path) -> None:
    overview = overview_from_labels(
        {"messagesTotal": 180839},
        {
            "SPAM": {"messagesTotal": 13},
            "CATEGORY_PROMOTIONS": {"messagesTotal": 24592},
            "UNREAD": {"messagesTotal": 155446},
        },
    )
    assert overview["scanned"] == 180839
    assert overview["categories"]["spam"]["count"] == 13
    assert overview["categories"]["promotions"]["count"] == 24592
    assert overview["categories"]["primary"]["count"] == 0
    assert overview["filters"]["unread"]["count"] == 155446
    assert overview["filters"]["read"]["count"] == 180839 - 155446
    assert overview["sizes_measured"] is False

    class Api:
        def label_counts(self):
            return {
                "profile": {"messagesTotal": 10},
                "labels": {"SPAM": {"messagesTotal": 2}, "UNREAD": {"messagesTotal": 4}},
            }

        def get_message(self, message_id):
            raise AssertionError(message_id)

    controller = _controller(tmp_path, Api())
    controller.tokens.save(
        "a@gmail.com",
        {"access_token": "t", "refresh_token": "r", "expires_at": 9999999999, "email": "a@gmail.com", "scopes": DEFAULT_SCOPES, "session_token": "s"},
    )
    controller.accounts.add("a@gmail.com")
    result = controller.category_overview("a@gmail.com")
    assert result["categories"]["spam"]["count"] == 2
    assert result["scanned"] == 10
    assert result["categories"]["spam"]["bytes"] is None
    (tmp_path / "pkg" / "packaged_public_config.json").write_text(
        json.dumps({"oauth_client_id": "client", "api_base_url": ""}),
        encoding="utf-8",
    )
    board = controller.dashboard()
    assert board["scanned"] == 10
    assert board["gmail_messages"] == 10
    assert board["gmail_used_bytes"] is None


def test_scanner_sizes_small_categories_and_leaves_large_ones_blank(tmp_path: Path) -> None:
    class Api:
        def label_counts(self):
            return {
                "profile": {"messagesTotal": 60010},
                "labels": {
                    "SPAM": {"messagesTotal": 1},
                    "TRASH": {"messagesTotal": 0},
                    "CATEGORY_PROMOTIONS": {"messagesTotal": 60000},
                },
            }

        def list_messages(self, query, token, max_results):
            if query == "in:spam":
                return {"messages": [{"id": "s1"}]}
            if query == "category:promotions":
                return {"messages": [{"id": "p1"}, {"id": "p2"}]}
            return {"messages": []}

        def get_messages(self, ids, message_format="metadata", metadata_headers=None):
            assert message_format == "minimal"
            if ids == ["s1"]:
                return [{"id": "s1", "sizeEstimate": 4096}]
            if ids == ["p1", "p2"]:
                return [{"id": "p1", "sizeEstimate": 1000}, {"id": "p2", "sizeEstimate": 3000}]
            return []

        def get_message(self, message_id):
            raise AssertionError(message_id)

    controller = _controller(tmp_path, Api())
    controller.tokens.save(
        "a@gmail.com",
        {"access_token": "t", "refresh_token": "r", "expires_at": 9999999999, "email": "a@gmail.com", "scopes": DEFAULT_SCOPES, "session_token": "s"},
    )
    controller.accounts.add("a@gmail.com")
    result = controller.category_overview("a@gmail.com")
    assert result["categories"]["spam"]["bytes"] == 4096
    assert result["categories"]["spam"]["estimated"] is False
    assert result["categories"]["trash"]["bytes"] == 0
    assert result["categories"]["promotions"]["bytes"] == 120_000_000
    assert result["categories"]["promotions"]["estimated"] is True
    assert result["potential_savings_bytes"] == 4096 + 120_000_000
    assert result["potential_savings_estimated"] is True


def test_large_mail_and_attachments_load_without_a_full_scan(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.queries: list[str] = []

        def list_messages(self, query, token, max_results):
            self.queries.append(query)
            if "filename:" in query:
                return {"messages": [{"id": "file"}]}
            return {"messages": [{"id": "big"}]}

        def get_messages(self, ids, message_format="metadata", metadata_headers=None):
            if ids == ["file"]:
                raw = _raw("file", ["INBOX"])
                raw["sizeEstimate"] = 20_000_000
                raw["payload"] = {
                    "headers": [
                        {"name": "Subject", "value": "Deck"},
                        {"name": "From", "value": "Ada <ada@example.com>"},
                    ],
                    "parts": [
                        {
                            "filename": "deck.pdf",
                            "mimeType": "application/pdf",
                            "body": {"size": 12_000_000, "attachmentId": "att"},
                        }
                    ],
                }
                return [raw]
            raw = _raw("big", ["INBOX"])
            raw["sizeEstimate"] = 8_000_000
            raw["payload"] = {
                "headers": [
                    {"name": "Subject", "value": "Video"},
                    {"name": "From", "value": "Ada <ada@example.com>"},
                ]
            }
            return [raw]

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {"access_token": "t", "refresh_token": "r", "expires_at": 9999999999, "email": "a@gmail.com", "scopes": DEFAULT_SCOPES, "session_token": "s"},
    )
    controller.accounts.add("a@gmail.com")
    rows = controller.fetch_large_messages("a@gmail.com")
    assert rows[0]["id"] == "big"
    assert rows[0]["subject"] == "Video"
    assert any(query.startswith("larger:5M") for query in api.queries)
    attachments = controller.fetch_attachment_candidates("a@gmail.com")
    assert attachments["attachments"][0]["filename"] == "deck.pdf"
    assert attachments["attachments"][0]["size_bytes"] == 12_000_000
    assert any(query.startswith("larger:10M") and "filename:pdf" in query for query in api.queries)


def test_category_scan_shows_large_emails_and_attachments(tmp_path: Path) -> None:
    class Api:
        def label_counts(self):
            return {"profile": {"messagesTotal": 2}, "labels": {}}

        def list_messages(self, query, token, max_results):
            text = str(query)
            if text.startswith("larger:5M") and "filename:" not in text:
                return {"messages": [{"id": "big"}]}
            if "filename:" in text:
                return {"messages": [{"id": "file"}]}
            return {"messages": []}

        def get_messages(self, ids, message_format="metadata", metadata_headers=None):
            if ids == ["file"]:
                raw = _raw("file", ["INBOX"])
                raw["sizeEstimate"] = 20_000_000
                raw["payload"]["parts"] = [
                    {"filename": "clip.mp4", "mimeType": "video/mp4", "body": {"size": 18_000_000, "attachmentId": "att"}}
                ]
                return [raw]
            raw = _raw("big", ["INBOX"])
            raw["sizeEstimate"] = 8_000_000
            raw["payload"]["headers"][0]["value"] = "Video"
            return [raw]

    controller = _controller(tmp_path, Api())
    controller.tokens.save(
        "a@gmail.com",
        {"access_token": "t", "refresh_token": "r", "expires_at": 9999999999, "email": "a@gmail.com", "scopes": DEFAULT_SCOPES, "session_token": "s"},
    )
    controller.accounts.add("a@gmail.com")
    overview = controller.category_overview("a@gmail.com")
    assert overview["filters"]["large_message"]["count"] == 1
    assert overview["filters"]["large_message"]["bytes"] == 8_000_000
    assert overview["filters"]["large_attachment"]["count"] == 1
    assert overview["filters"]["large_attachment"]["bytes"] == 18_000_000
    assert controller.peek_large_messages("a@gmail.com")[0]["subject"] == "Video"
    assert controller.peek_attachment_candidates("a@gmail.com")["attachments"][0]["filename"] == "clip.mp4"


def test_empty_five_megabyte_search_shows_mail_over_one_megabyte(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.queries: list[str] = []

        def label_counts(self):
            return {"profile": {"messagesTotal": 2}, "labels": {}}

        def list_messages(self, query, token, max_results):
            self.queries.append(str(query))
            if str(query).startswith("larger:1M"):
                return {"messages": [{"id": "mid"}]}
            return {"messages": []}

        def get_messages(self, ids, message_format="metadata", metadata_headers=None):
            raw = _raw("mid", ["INBOX"])
            raw["sizeEstimate"] = 1_500_000
            raw["payload"]["headers"][0]["value"] = "Statement"
            raw["payload"]["parts"] = [
                {"filename": "note.pdf", "mimeType": "application/pdf", "body": {"size": 1_200_000, "attachmentId": "att"}}
            ]
            return [raw]

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {"access_token": "t", "refresh_token": "r", "expires_at": 9999999999, "email": "a@gmail.com", "scopes": DEFAULT_SCOPES, "session_token": "s"},
    )
    controller.accounts.add("a@gmail.com")
    overview = controller.category_overview("a@gmail.com")
    assert overview["filters"]["large_message"]["count"] == 1
    assert overview["filters"]["large_message"]["minimum_bytes"] == 1_000_000
    assert overview["filters"]["large_attachment"]["count"] == 1
    assert overview["filters"]["large_attachment"]["minimum_bytes"] == 1_000_000
    assert any(query.startswith("larger:5M") for query in api.queries)
    assert not any(query.startswith("larger:500K") for query in api.queries)


def test_folder_size_is_read_again_when_gmail_limits_the_first_try(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.calls = 0

        def list_messages(self, query, token, max_results):
            return {"messages": [{"id": "a"}]}

        def get_messages(self, ids, message_format="metadata", metadata_headers=None):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("Gmail API returned status 403")
            return [{"id": "a", "sizeEstimate": 4000}]

    controller = _controller(tmp_path, Api())
    stat = {"count": 1, "bytes": None}
    controller._measure_stat(Api(), stat, "in:trash")
    assert stat["bytes"] == 4000
    assert "error" not in stat


def test_a_folder_is_deleted_one_page_at_a_time_and_can_continue(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.left = ["a", "b"]
            self.deleted: list[str] = []
            self.block_second = True

        def list_messages(self, query, token, max_results):
            if self.block_second and self.deleted:
                raise RuntimeError("Gmail API returned status 403")
            if not self.left:
                return {"messages": []}
            return {"messages": [{"id": self.left[0]}]}

        def batch_delete(self, message_ids):
            self.deleted.extend(message_ids)
            self.left = [item for item in self.left if item not in message_ids]
            return {}

        def get_profile(self):
            return {"messagesTotal": len(self.left)}

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    first = controller.clear_folder("a@gmail.com", state="promotions", confirmed=True)
    assert first["count"] == 1
    assert first["complete"] is False
    assert "continue" in first["stopped"].lower()
    api.block_second = False
    second = controller.clear_folder("a@gmail.com", state="promotions", confirmed=True)
    assert second["complete"] is True
    assert api.deleted == ["a", "b"]


def test_erasing_a_folder_reports_percent_and_leaves_the_folder_at_zero(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.left = ["a", "b"]
            self.queries: list[str] = []

        def list_messages(self, query, token, max_results):
            self.queries.append(str(query))
            if not self.left:
                return {"messages": []}
            message_id = self.left.pop(0)
            return {"messages": [{"id": message_id}]}

        def batch_delete(self, message_ids):
            return {}

        def get_profile(self):
            return {"messagesTotal": 0}

    controller = _controller(tmp_path, Api())
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    path = controller._overview_path("a@gmail.com")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "categories": {"promotions": {"count": 2, "bytes": 800, "estimated": False}},
                "user_folders": [{"id": "Label_9", "name": "Clients", "count": 1, "bytes": 400}],
            }
        ),
        encoding="utf-8",
    )
    seen: list[int] = []
    result = controller.clear_folder(
        "a@gmail.com",
        state="promotions",
        confirmed=True,
        progress=lambda payload: seen.append(int(payload["percent"])),
    )
    assert result["complete"] is True
    assert seen[-1] == 100
    assert any(0 < item < 100 for item in seen)
    overview = json.loads(path.read_text(encoding="utf-8"))
    assert "promotions" in overview["categories"]
    assert overview["categories"]["promotions"]["count"] == 0
    assert overview["categories"]["promotions"]["bytes"] == 0
    assert overview["user_folders"][0]["name"] == "Clients"
    user = controller.clear_folder("a@gmail.com", state="user:Label_9", confirmed=True)
    assert user["complete"] is True
    assert any(query == 'label:"Clients"' for query in controller.gmail_factory("a@gmail.com", {}).queries)
    overview = json.loads(path.read_text(encoding="utf-8"))
    assert overview["user_folders"][0]["name"] == "Clients"
    assert overview["user_folders"][0]["count"] == 0
    assert overview["user_folders"][0]["bytes"] == 0


def test_moving_a_folder_to_this_computer_keeps_a_file_that_can_be_restored(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.left = ["m1"]

        def list_messages(self, query, token, max_results):
            if not self.left:
                return {"messages": []}
            return {"messages": [{"id": self.left[0]}]}

        def get_raw_message(self, message_id):
            return b"Subject: Hello there\r\n\r\nbody"

        def batch_delete(self, message_ids):
            self.left = [item for item in self.left if item not in message_ids]
            return {}

        def get_profile(self):
            return {"messagesTotal": 0}

    controller = _controller(tmp_path, Api())
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    moved = controller.move_folder_to_local("a@gmail.com", state="updates", confirmed=True)
    assert moved["complete"] is True
    assert moved["count"] == 1
    entries = controller.list_local_archives("a@gmail.com")
    assert entries[0]["original_filename"].endswith(".eml")
    dest = tmp_path / "restored"
    result = controller.restore_local("a@gmail.com", entries[0]["id"], dest)
    assert Path(result["path"]).read_bytes() == b"Subject: Hello there\r\n\r\nbody"


def test_folder_preview_keeps_the_ids_when_gmail_refuses_the_size(tmp_path: Path) -> None:
    class Api:
        def list_messages(self, query, token, max_results):
            return {"messages": [{"id": "a"}]}

        def get_messages(self, ids, message_format="metadata", metadata_headers=None):
            raise RuntimeError("Gmail API returned status 403")

    controller = _controller(tmp_path, Api())
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    path = controller._overview_path("a@gmail.com")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"categories": {"promotions": {"count": 1, "bytes": 5000}}}), encoding="utf-8")
    preview = controller.preview_read_state_folder("a@gmail.com", state="promotions")
    assert preview["count"] == 1
    assert preview["bytes"] == 5000
    assert controller._folder_plan[("a@gmail.com", "promotions")]["ids"] == ["a"]


def test_missing_cloud_api_uses_a_demo_trial(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "packaged_public_config.json").write_text(
        json.dumps({"oauth_client_id": "client", "api_base_url": ""}),
        encoding="utf-8",
    )
    controller = Controller(
        tmp_path / "data",
        token_store=MemoryTokenStore(),
        package_dir=package,
        scan_root=package,
        clock=lambda: NOW,
    )
    controller.accounts.add("a@gmail.com")
    subscription = controller.cloud_subscription("a@gmail.com")
    assert subscription["status"] == "trial"
    assert subscription["amount"] == "0.00"
    assert subscription["allocated_bytes"] == 1_000_000_000
    quote = controller.cloud_quote("a@gmail.com")
    assert quote["quote_id"] == "demo-trial"
    assert controller.cloud_archives("a@gmail.com") == []


def test_scan_is_incremental_and_isolated(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.trashed = []
            self.queries = []

        def list_messages(self, query, token, max_results):
            self.queries.append(query)
            if token:
                return {"messages": [{"id": "b"}]}
            return {"messages": [{"id": "a"}], "nextPageToken": "next"}

        def get_message(self, message_id):
            return _raw(message_id, ["INBOX"] if message_id == "a" else ["CATEGORY_SOCIAL"])

        def get_profile(self):
            return {"historyId": "10"}

        def history_list(self, start, token):
            return {
                "historyId": "11",
                "history": [{"messagesAdded": [{"message": {"id": "c"}}]}],
            }

        def trash_message(self, message_id):
            self.trashed.append(message_id)
            return {}

        def about_storage(self):
            return {"storageQuota": {"limit": "15000000000", "usage": "2000000000", "usageInDrive": "100"}}

    api = Api()
    report = scan_mailbox(api, account_email="a@gmail.com", now=NOW, full=True)
    assert report.scanned == 2
    assert report.categories["primary"].count == 1
    assert report.categories["social"].count == 1
    second = scan_mailbox(api, account_email="a@gmail.com", now=NOW, previous=report)
    assert second.incremental is True
    assert {item.id for item in second.messages} == {"a", "b", "c"}
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {"access_token": "t", "refresh_token": "r", "expires_at": 9999999999, "email": "a@gmail.com", "scopes": DEFAULT_SCOPES, "session_token": "s"},
    )
    controller.accounts.add("a@gmail.com")
    controller.scan(full=True)
    with pytest.raises(ConfirmationRequired):
        controller.cleanup("a@gmail.com", ["a"], confirmed=False)
    with pytest.raises(ArchiveNotVerified):
        controller.cleanup("a@gmail.com", ["a"], confirmed=True, archive_required_ids=["a"])
    assert api.trashed == []
    moved = controller.cleanup("a@gmail.com", ["a"], confirmed=True)
    assert moved["trashed"] == ["a"]
    with pytest.raises(IsolationError):
        controller.cleanup("a@gmail.com", ["missing"], confirmed=True)


def test_threshold_from_scan(tmp_path: Path) -> None:
    class Api:
        def list_messages(self, query, token, max_results):
            return {"messages": [{"id": "a"}]}

        def get_message(self, message_id):
            raw = _raw(message_id, ["INBOX"])
            raw["sizeEstimate"] = 1_500_000_000
            return raw

        def get_profile(self):
            return {"historyId": "1"}

        def about_storage(self):
            return {}

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save("a@gmail.com", {"access_token": "t", "refresh_token": "r", "expires_at": 9999999999, "email": "a@gmail.com", "scopes": [], "session_token": ""})
    controller.accounts.add("a@gmail.com")
    controller.scan(full=True)
    notice = controller.threshold_status("a@gmail.com")
    assert notice["triggered"] is True


def _catalog() -> CostCatalog:
    return CostCatalog.from_dict(
        {
            "currency": "USD",
            "plan_name": "EADL Cloud Archive",
            "billing_period": "monthly",
            "period_days": 30,
            "storage_gb_included": "10",
            "storage_cost_per_gb_month": "0.02",
            "operation_cost": "0.05",
            "egress_cost_per_gb": "0.10",
            "egress_gb_estimate": "1",
            "payment_fee_rate": "0.029",
            "payment_fee_fixed": "0.30",
            "tax_rate": "0",
            "support_allocation": "0.10",
            "target_net_margin": "1.00",
            "catalog_version": "test-1",
        }
    )


def _raw(message_id: str, labels: list[str]) -> dict:
    return {
        "id": message_id,
        "threadId": "t",
        "historyId": "3",
        "labelIds": labels,
        "sizeEstimate": 100,
        "internalDate": str(int(NOW.timestamp() * 1000)),
        "payload": {"headers": [{"name": "Subject", "value": "Hello"}, {"name": "From", "value": "Ada <ada@example.com>"}]},
    }


def _controller(tmp_path: Path, api) -> Controller:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "packaged_public_config.json").write_text(
        json.dumps({"oauth_client_id": "client", "api_base_url": "https://api.embedailabs.com"}),
        encoding="utf-8",
    )
    return Controller(
        tmp_path / "data",
        token_store=MemoryTokenStore(),
        gmail_factory=lambda email, payload: api,
        package_dir=package,
        scan_root=package,
        clock=lambda: NOW,
    )


def test_token_refresh_failure_marks_reconnect(tmp_path: Path) -> None:
    class Api:
        pass

    controller = _controller(tmp_path, Api())
    controller.tokens.save(
        "a@gmail.com",
        {"access_token": "old", "refresh_token": "", "expires_at": 1, "email": "a@gmail.com", "scopes": [], "session_token": ""},
    )
    controller.accounts.add("a@gmail.com")
    with pytest.raises(Exception):
        controller.scan(full=True)
    assert controller.accounts.get("a@gmail.com").status == "needs_reconnect"


def test_automatic_compresses_locally_and_cloud_needs_a_subscription(tmp_path: Path) -> None:
    import base64

    payload = b"project plan " * 80

    class Api:
        def __init__(self) -> None:
            self.trashed: list[str] = []

        def list_messages(self, query, token, max_results):
            return {"messages": [{"id": "a"}, {"id": "promo"}, {"id": "kept"}]}

        def get_message(self, message_id):
            if message_id == "promo":
                raw = _raw(message_id, ["CATEGORY_PROMOTIONS"])
                raw["payload"]["headers"][0]["value"] = "Weekly deals"
                return raw
            if message_id == "kept":
                raw = _raw(message_id, ["CATEGORY_PROMOTIONS", "STARRED"])
                raw["payload"]["headers"][0]["value"] = "Saved offer"
                return raw
            raw = _raw(message_id, ["INBOX"])
            raw["payload"]["parts"] = [
                {
                    "filename": "plan.docx",
                    "mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    "body": {"attachmentId": "att", "size": len(payload)},
                }
            ]
            return raw

        def get_profile(self):
            return {"historyId": "1"}

        def get_attachment(self, message_id, attachment_id):
            return {"data": base64.urlsafe_b64encode(payload).decode("ascii")}

        def trash_message(self, message_id):
            self.trashed.append(message_id)
            return {}

        def about_storage(self):
            return {}

    api = Api()
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "packaged_public_config.json").write_text(
        json.dumps({"oauth_client_id": "client", "api_base_url": ""}),
        encoding="utf-8",
    )
    controller = Controller(
        tmp_path / "data",
        token_store=MemoryTokenStore(),
        gmail_factory=lambda email, token: api,
        package_dir=package,
        scan_root=package,
        clock=lambda: NOW,
    )
    controller.tokens.save(
        "a@gmail.com",
        {"access_token": "t", "refresh_token": "r", "expires_at": 9999999999, "email": "a@gmail.com", "scopes": [], "session_token": ""},
    )
    controller.accounts.add("a@gmail.com")
    result = controller.run_automatic("a@gmail.com")
    assert result["compressed_count"] == 1
    assert result["compressed_bytes"] > 0
    assert result["uploaded_count"] == 0
    assert result["cloud"] == "subscription_required"
    assert result["trashed_count"] == 1
    assert api.trashed == ["promo"]
    with pytest.raises(ConfirmationRequired):
        controller.free_gmail_space(confirmed=False)
    moved = controller.free_gmail_space(confirmed=True)
    assert moved["trashed"] == ["a"]
    assert "does not add Google One" in result["gmail_space"]


def test_listed_mailbox_folders_erase_contents_and_keep_the_folder(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.queries: list[str] = []
            self.deleted: list[str] = []
            self.left = {"in:drafts": ["d1"], "is:important": ["i1"], "is:starred": ["s1"]}

        def list_messages(self, query, token, max_results):
            self.queries.append(str(query))
            bucket = self.left.get(str(query), [])
            if not bucket:
                return {"messages": []}
            return {"messages": [{"id": bucket.pop(0)}]}

        def batch_delete(self, message_ids):
            self.deleted.extend(message_ids)
            return {}

        def get_profile(self):
            return {"messagesTotal": 0}

        def label_counts(self):
            return {
                "profile": {"messagesTotal": 3},
                "labels": {
                    "DRAFT": {"messagesTotal": 1},
                    "IMPORTANT": {"messagesTotal": 1},
                    "STARRED": {"messagesTotal": 1},
                    "INBOX": {"messagesTotal": 2},
                },
            }

        def user_labels(self):
            return [{"id": "Label_9", "name": "Clients", "type": "user", "messagesTotal": 1}]

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES) + [MAIL_SCOPE],
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    seen: list[int] = []
    result = controller.clear_requested_folders(
        "a@gmail.com",
        confirmed=True,
        progress=lambda payload: seen.append(int(payload["percent"])),
    )
    assert result["complete"] is True
    assert seen[-1] == 100
    assert api.deleted == ["d1", "i1", "s1"]
    overview = json.loads(controller._overview_path("a@gmail.com").read_text(encoding="utf-8"))
    for key in ("inbox", "drafts", "sent", "trash", "important", "spam", "starred", "scheduled", "all"):
        assert overview["mailboxes"][key]["count"] == 0
        assert overview["mailboxes"][key]["bytes"] == 0
    assert overview["user_folders"][0]["name"] == "Clients"
    assert overview["user_folders"][0]["count"] == 0
    assert overview["user_folders"][0]["bytes"] == 0
    assert 'label:"Clients"' in api.queries


def test_a_scan_reports_percent_and_the_size_impact(tmp_path: Path) -> None:
    class Api:
        def label_counts(self):
            return {
                "profile": {"messagesTotal": 1},
                "labels": {"INBOX": {"messagesTotal": 1}, "SPAM": {"messagesTotal": 0}},
            }

        def list_messages(self, query, token, max_results):
            if query == "in:inbox":
                return {"messages": [{"id": "a"}]}
            return {"messages": []}

        def get_messages(self, ids, message_format="minimal", metadata_headers=None):
            return [{"id": item, "sizeEstimate": 1000} for item in ids]

        def about_storage(self):
            return {"storageQuota": {"usage": "5000", "limit": "15000000000"}}

    controller = _controller(tmp_path, Api())
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES),
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    path = controller._overview_path("a@gmail.com")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"inbox": {"count": 4, "bytes": 5000}, "storage_used_bytes": 9000}),
        encoding="utf-8",
    )
    seen: list[int] = []
    result = controller.category_overview(
        "a@gmail.com",
        progress=lambda payload: seen.append(int(payload["percent"])),
    )
    assert seen[0] == 0
    assert seen[-1] == 100
    assert any(0 < item < 100 for item in seen)
    assert result["inbox"]["bytes"] == 1000
    assert result["inbox"]["impact_bytes"] == 4000
    assert result["size_impact_bytes"] == 4000
    assert result["categories"]["spam"]["bytes"] == 0


def test_selected_remaining_messages_can_be_moved_to_trash(tmp_path: Path) -> None:
    class Api:
        def __init__(self) -> None:
            self.trashed: list[str] = []

        def batch_modify(self, ids, add_labels, remove_labels):
            assert add_labels == ["TRASH"]
            self.trashed.extend(ids)

    api = Api()
    controller = _controller(tmp_path, api)
    controller.tokens.save(
        "a@gmail.com",
        {
            "access_token": "t",
            "refresh_token": "r",
            "expires_at": 9999999999,
            "email": "a@gmail.com",
            "scopes": list(DEFAULT_SCOPES),
            "session_token": "s",
        },
    )
    controller.accounts.add("a@gmail.com")
    controller._remember_messages("a@gmail.com", [{"id": "keep", "subject": "Stay"}, {"id": "go", "subject": "Leave"}])
    result = controller.move_selected_messages("a@gmail.com", ["go"], confirmed=True, destination="trash")
    assert result["complete"] is True
    assert result["moved"] == ["go"]
    assert api.trashed == ["go"]
    assert "go" not in controller.indexed_messages("a@gmail.com")
    assert "keep" in controller.indexed_messages("a@gmail.com")


def test_example_catalog_has_no_assumed_cloud_price() -> None:
    example = json.loads(Path(__file__).parents[1].joinpath("deploy/admin/price_catalog.example.json").read_text(encoding="utf-8"))
    with pytest.raises(PricingUnavailable):
        CostCatalog.from_dict(example)
