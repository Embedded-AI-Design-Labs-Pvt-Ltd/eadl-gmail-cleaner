"""API tests with a fake Google token service and an in-memory bucket."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx

from fastapi.testclient import TestClient

from eadl_backend.main import create_app
from eadl_backend.storage import MemoryStorage, open_storage
from eadl_backend.security import decode_jwt, encode_jwt, sign_webhook
from eadl_gmail_cleaner.billing.pricing import CostCatalog, quote_with_additional_gb

NOW = datetime(2026, 1, 15, tzinfo=timezone.utc)
SECRET = "test-jwt-secret-must-be-32-characters"
WEBHOOK = "test-webhook-secret-value"
CLIENT_ID = "eadl-public-client"
CLIENT_SECRET = "server-side-oauth-secret"


class FakeGoogle:
    def exchange(self, **kwargs):
        email = "a@gmail.com" if kwargs["code"] == "code-a" else "b@gmail.com"
        return {
            "access_token": f"access-{email}",
            "refresh_token": f"refresh-{email}",
            "expires_in": 3600,
            "email": email,
            "sub": f"sub-{email}",
            "scopes": ["openid", "email", "https://www.googleapis.com/auth/gmail.modify"],
        }

    def refresh(self, **kwargs):
        return {
            "access_token": "renewed",
            "refresh_token": kwargs["refresh_token"],
            "expires_in": 3600,
            "email": "a@gmail.com",
            "sub": "sub-a@gmail.com",
            "scopes": ["openid"],
        }


def _catalog() -> dict:
    return {
        "currency": "USD",
        "plan_name": "EADL Cloud Archive",
        "billing_period": "monthly",
        "period_days": 30,
        "storage_gb_included": "1",
        "storage_cost_per_gb_month": "0.02",
        "operation_cost": "0.01",
        "egress_cost_per_gb": "0.12",
        "egress_gb_estimate": "0.5",
        "payment_fee_rate": "0.029",
        "payment_fee_fixed": "0.30",
        "tax_rate": "0.0",
        "support_allocation": "0.05",
        "target_net_margin": "1.00",
        "catalog_version": "test-api",
    }


def _app(clock=None, billing="mock"):
    holder = {"now": NOW}

    def current():
        return holder["now"]

    app = create_app(
        {
            "database_url": "sqlite:///:memory:",
            "jwt_secret": SECRET,
            "client_secret": CLIENT_SECRET,
            "oauth_client_id": CLIENT_ID,
            "webhook_secret": WEBHOOK,
            "catalog": _catalog(),
            "storage": MemoryStorage(),
            "storage_name": "memory",
            "exchanger": FakeGoogle(),
            "allow_mock": billing == "mock",
            "billing_mode": "unconfigured" if billing == "off" else billing,
            "retention_days": 30,
            "clock": clock or current,
        }
    )
    app.state.clock_holder = holder
    return app


def _session(user_id: str, moment: datetime) -> str:
    return encode_jwt({"sub": user_id, "email": "a@gmail.com", "exp": int(moment.timestamp()) + 3600}, SECRET)


def _login(client: TestClient, code: str) -> tuple[str, str]:
    response = client.post(
        "/v1/oauth/exchange",
        json={"code": code, "code_verifier": "verifier", "redirect_uri": "http://127.0.0.1/callback", "client_id": CLIENT_ID},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["refresh_token"]
    assert CLIENT_SECRET not in json.dumps(body)
    user_id = decode_jwt(body["session_token"], SECRET, now=int(NOW.timestamp()))["sub"]
    return body["session_token"], user_id


def test_storage_uses_the_private_bucket_only_when_configured(monkeypatch) -> None:
    monkeypatch.delenv("EADL_GCS_BUCKET", raising=False)
    storage, name = open_storage()
    assert name == "memory"
    assert isinstance(storage, MemoryStorage)

    class FakeBucket:
        def __init__(self, bucket_name: str) -> None:
            self.bucket_name = bucket_name

    monkeypatch.setenv("EADL_GCS_BUCKET", "eadl-private")
    monkeypatch.setattr("eadl_backend.storage.GoogleCloudStorage", FakeBucket)
    storage, name = open_storage()
    assert name == "gcs"
    assert storage.bucket_name == "eadl-private"
    body = TestClient(_app()).get("/v1/health").json()
    assert body["storage"] == "memory"


def test_health_hides_secrets() -> None:
    client = TestClient(_app())
    body = client.get("/v1/health").json()
    assert body["secrets_embedded"] is False
    assert body["oauth_configured"] is True
    assert CLIENT_SECRET not in json.dumps(body)


def test_oauth_missing_admin_setup_is_rejected() -> None:
    app = create_app(
        {
            "database_url": "sqlite:///:memory:",
            "jwt_secret": SECRET,
            "client_secret": "",
            "oauth_client_id": "",
            "webhook_secret": WEBHOOK,
            "catalog": _catalog(),
            "storage": MemoryStorage(),
            "storage_name": "memory",
            "exchanger": FakeGoogle(),
            "clock": lambda: NOW,
        }
    )
    response = TestClient(app).post(
        "/v1/oauth/exchange",
        json={"code": "x", "code_verifier": "y", "redirect_uri": "http://127.0.0.1/callback", "client_id": "other"},
    )
    assert response.status_code == 503


def test_tenant_isolation_billing_and_retention() -> None:
    app = _app()
    client = TestClient(app)
    token_a, user_a = _login(client, "code-a")
    token_b, _user_b = _login(client, "code-b")
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    quote = client.get("/v1/billing/quote", headers=headers_a)
    assert quote.status_code == 200
    priced = quote.json()
    assert priced["net_margin"] == "1.00"
    refused = client.post("/v1/billing/checkout", headers=headers_a, json={"quote_id": priced["quote_id"], "consent": False})
    assert refused.status_code == 400
    paid = client.post("/v1/billing/checkout", headers=headers_a, json={"quote_id": priced["quote_id"], "consent": True})
    assert paid.status_code == 200
    again = client.post("/v1/billing/checkout", headers=headers_a, json={"quote_id": "stale", "consent": True})
    assert again.status_code == 409

    data = b"archive-bytes"
    import hashlib

    digest = hashlib.sha256(data).hexdigest()
    started = client.post(
        "/v1/archive/uploads",
        headers=headers_a,
        json={"filename": "clip.mp4", "mime_type": "video/mp4", "size_bytes": len(data), "sha256": digest, "message_id": "m1", "confirmed": True},
    )
    assert started.status_code == 200, started.text
    upload_id = started.json()["upload_id"]
    chunk = client.put(
        f"/v1/archive/uploads/{upload_id}/chunks",
        headers={**headers_a, "Content-Range": f"bytes 0-{len(data) - 1}/{len(data)}"},
        content=data,
    )
    assert chunk.status_code == 200
    bad = client.put(
        f"/v1/archive/uploads/{upload_id}/chunks",
        headers={**headers_a, "Content-Range": "bytes 0-0/1"},
        content=b"x",
    )
    assert bad.status_code == 409
    done = client.post(f"/v1/archive/uploads/{upload_id}/complete", headers=headers_a)
    assert done.status_code == 200
    assert done.json()["sha256"] == digest
    assert done.json()["verified"] is True

    listing = client.get("/v1/archive", headers=headers_b)
    assert listing.json()["objects"] == []
    missing = client.get(f"/v1/archive/{done.json()['id']}/content", headers=headers_b)
    assert missing.status_code == 404
    own = client.get(f"/v1/archive/{done.json()['id']}/content", headers=headers_a)
    assert own.content == data

    sub = client.get("/v1/subscription", headers=headers_a).json()
    assert sub["status"] == "active"
    assert sub["used_bytes"] == len(data)
    assert sub["allocated_bytes"] > sub["used_bytes"]

    failed = {
        "id": "evt-fail",
        "type": "payment_failed",
        "user_id": user_a,
    }
    raw = json.dumps(failed).encode()
    signature = sign_webhook(raw, WEBHOOK, int(NOW.timestamp()))
    first = client.post("/v1/billing/webhook", content=raw, headers={"X-EADL-Signature": signature})
    assert first.json()["applied"] is True
    second = client.post("/v1/billing/webhook", content=raw, headers={"X-EADL-Signature": signature})
    assert second.json()["applied"] is False
    tampered = client.post("/v1/billing/webhook", content=raw, headers={"X-EADL-Signature": "t=1,v1=deadbeef"})
    assert tampered.status_code == 400
    assert client.get("/v1/archive", headers=headers_a).json()["objects"]

    blocked = client.post(
        "/v1/archive/uploads",
        headers=headers_a,
        json={"filename": "b.txt", "mime_type": "text/plain", "size_bytes": 1, "sha256": digest, "message_id": "m2", "confirmed": True},
    )
    assert blocked.status_code == 402

    refund = {"id": "evt-refund", "type": "refund", "user_id": user_a}
    raw_refund = json.dumps(refund).encode()
    client.post(
        "/v1/billing/webhook",
        content=raw_refund,
        headers={"X-EADL-Signature": sign_webhook(raw_refund, WEBHOOK, int(NOW.timestamp()))},
    )
    assert client.get("/v1/archive", headers=headers_a).json()["objects"]

    silent = client.delete(f"/v1/archive/{done.json()['id']}", headers=headers_a, params={"confirm": False})
    assert silent.status_code == 400
    closed = client.post("/v1/account/close", headers=headers_a, json={"confirm": True, "phrase": "DELETE MY CLOUD ARCHIVE"})
    assert closed.json()["deleted"] is False
    early = client.post("/v1/account/close/execute", headers=headers_a, json={"confirm": True})
    assert early.status_code == 409
    later = NOW + timedelta(days=31)
    app.state.clock_holder["now"] = later
    headers_a = {"Authorization": f"Bearer {_session(user_a, later)}"}
    finished = client.post("/v1/account/close/execute", headers=headers_a, json={"confirm": True})
    assert finished.status_code == 200
    assert finished.json()["deleted_objects"] == 1
    assert client.get("/v1/archive", headers=headers_a).json()["objects"] == []


def test_cancelled_subscription_keeps_data_until_renewal_then_blocks_uploads() -> None:
    app = _app()
    client = TestClient(app)
    token, user_id = _login(client, "code-a")
    headers = {"Authorization": f"Bearer {token}"}
    quote = client.get("/v1/billing/quote", headers=headers).json()
    client.post("/v1/billing/checkout", headers=headers, json={"quote_id": quote["quote_id"], "consent": True})
    event = {"id": "evt-cancel", "type": "cancelled", "user_id": user_id}
    raw = json.dumps(event).encode()
    client.post("/v1/billing/webhook", content=raw, headers={"X-EADL-Signature": sign_webhook(raw, WEBHOOK, int(NOW.timestamp()))})
    # Still inside the paid period.
    started = client.post(
        "/v1/archive/uploads",
        headers=headers,
        json={"filename": "a.txt", "mime_type": "text/plain", "size_bytes": 4, "sha256": "abcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcd", "message_id": "m", "confirmed": True},
    )
    assert started.status_code == 200
    later_at = NOW + timedelta(days=31)
    app.state.clock_holder["now"] = later_at
    headers = {"Authorization": f"Bearer {_session(user_id, later_at)}"}
    later = client.post(
        "/v1/archive/uploads",
        headers=headers,
        json={"filename": "b.txt", "mime_type": "text/plain", "size_bytes": 4, "sha256": "abcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcdabcd", "message_id": "m2", "confirmed": True},
    )
    assert later.status_code == 402


def test_payments_are_unavailable_until_a_provider_is_configured() -> None:
    client = TestClient(_app(billing="off"))
    token, _user = _login(client, "code-a")
    quote = client.get("/v1/billing/quote", headers={"Authorization": f"Bearer {token}"}).json()
    response = client.post(
        "/v1/billing/checkout",
        headers={"Authorization": f"Bearer {token}"},
        json={"quote_id": quote["quote_id"], "consent": True},
    )
    assert response.status_code == 503


def test_desktop_sign_in_uses_backend_and_keeps_the_token_out_of_files(tmp_path) -> None:
    from urllib.parse import parse_qs, urlparse

    from eadl_gmail_cleaner.security.token_store import MemoryTokenStore
    from eadl_gmail_cleaner.services.controller import Controller

    app = _app()
    api = TestClient(app)

    def handler(request: httpx.Request) -> httpx.Response:
        response = api.request(request.method, request.url.path, content=request.content, headers={"content-type": "application/json"})
        return httpx.Response(response.status_code, content=response.content)

    transport = httpx.MockTransport(handler)
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "packaged_public_config.json").write_text(
        json.dumps({"oauth_client_id": CLIENT_ID, "api_base_url": "https://api.embedailabs.com"}),
        encoding="utf-8",
    )

    def opener(url: str) -> None:
        query = parse_qs(urlparse(url).query)
        assert "password" not in url.lower()
        httpx.get(query["redirect_uri"][0], params={"code": "code-a", "state": query["state"][0]}, timeout=5)

    controller = Controller(
        tmp_path / "data",
        token_store=MemoryTokenStore(),
        package_dir=package,
        scan_root=package,
        transport=transport,
        opener=opener,
        clock=lambda: NOW,
    )
    account = controller.connect_google("a@gmail.com", timeout=5)
    assert account["email"] == "a@gmail.com"
    saved = controller.tokens.load("a@gmail.com")
    assert saved["refresh_token"] == "refresh-a@gmail.com"
    registry = (tmp_path / "data" / "accounts.json").read_text(encoding="utf-8")
    assert "refresh-a@gmail.com" not in registry
    assert "access-a@gmail.com" not in registry


def test_quote_matches_shared_formula() -> None:
    catalog = CostCatalog.from_dict(_catalog())
    expected = quote_with_additional_gb(catalog)
    client = TestClient(_app())
    token, _user = _login(client, "code-a")
    body = client.get("/v1/billing/quote", headers={"Authorization": f"Bearer {token}"}).json()
    assert body["quote_id"] == expected.quote_id
    assert body["total"] == format(expected.total, "f")
