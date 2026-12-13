"""EADL HTTPS API for OAuth exchange, private archive storage, and billing."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from eadl_backend.db import AuditEvent, PaymentEvent, StorageObject, Subscription, UploadSession, User, init_db, make_engine, make_session_factory
from eadl_backend.security import decode_jwt, encode_jwt, verify_webhook
from eadl_backend.storage import open_storage
from eadl_gmail_cleaner.billing.pricing import CostCatalog, quote_with_additional_gb
from eadl_gmail_cleaner.errors import PricingUnavailable

TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
GB = 1_000_000_000
CLOSE_PHRASE = "DELETE MY CLOUD ARCHIVE"


class OAuthExchangeIn(BaseModel):
    code: str
    code_verifier: str
    redirect_uri: str
    client_id: str


class OAuthRefreshIn(BaseModel):
    refresh_token: str
    client_id: str


class CheckoutIn(BaseModel):
    quote_id: str
    consent: bool = False


class UploadIn(BaseModel):
    filename: str
    mime_type: str
    size_bytes: int = Field(ge=1)
    sha256: str
    message_id: str
    confirmed: bool = False


class CloseIn(BaseModel):
    confirm: bool = False
    phrase: str = ""


class ConfirmIn(BaseModel):
    confirm: bool = False


class GoogleExchanger:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.transport = transport

    def exchange(self, *, code: str, verifier: str, redirect: str, client_id: str, client_secret: str) -> dict:
        return self._token(
            {
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect,
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "authorization_code",
            }
        )

    def refresh(self, *, refresh_token: str, client_id: str, client_secret: str) -> dict:
        return self._token(
            {
                "refresh_token": refresh_token,
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "refresh_token",
            }
        )

    def _token(self, form: dict) -> dict:
        with httpx.Client(transport=self.transport, timeout=30) as client:
            token_response = client.post(TOKEN_URL, data=form)
            if token_response.status_code >= 400:
                raise HTTPException(status_code=401, detail="Google did not accept the sign-in code.")
            token = token_response.json()
            info = client.get(USERINFO_URL, headers={"Authorization": f"Bearer {token['access_token']}"})
            if info.status_code >= 400:
                raise HTTPException(status_code=401, detail="Google did not return the account identity.")
            profile = info.json()
        return {
            "access_token": token["access_token"],
            "refresh_token": token.get("refresh_token") or "",
            "expires_in": int(token.get("expires_in") or 3600),
            "email": str(profile.get("email") or "").lower(),
            "sub": str(profile.get("sub") or ""),
            "scopes": str(token.get("scope") or "").split(),
        }


def create_app(config: dict | None = None) -> FastAPI:
    settings = _settings(config or {})
    if len(settings["jwt_secret"]) < 32:
        raise RuntimeError("EADL_JWT_SECRET must be at least 32 characters and is not given a default.")
    engine = make_engine(settings["database_url"])
    init_db(engine)
    sessions = make_session_factory(engine)
    app = FastAPI(title="EADL AI Gmail Cleaner API", version="2.0.0")
    app.state.settings = settings
    app.state.sessions = sessions
    app.state.storage = settings["storage"]
    app.state.exchanger = settings["exchanger"]

    def clock() -> datetime:
        return settings["clock"]()

    def audit(user_id: str | None, action: str, detail: str) -> None:
        text = detail.replace(settings["client_secret"], "[redacted]") if settings["client_secret"] else detail
        with sessions() as db:
            db.add(AuditEvent(user_id=user_id, action=action, detail=text[:500], created_at=clock().isoformat()))
            db.commit()

    def current_user(authorization: str = Header(default="")) -> User:
        if not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="Sign in again to continue.")
        token = authorization.split(" ", 1)[1].strip()
        try:
            payload = decode_jwt(token, settings["jwt_secret"], now=int(clock().timestamp()))
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        with sessions() as db:
            user = db.get(User, payload["sub"])
            if user is None:
                raise HTTPException(status_code=401, detail="Sign in again to continue.")
            db.expunge(user)
            return user

    def issue_session(user: User) -> str:
        exp = int(clock().timestamp()) + 3600
        return encode_jwt({"sub": user.id, "email": user.email, "exp": exp}, settings["jwt_secret"])

    def public_token(google: dict, user: User, refresh_token: str) -> dict:
        return {
            "access_token": google["access_token"],
            "refresh_token": refresh_token,
            "expires_at": int(clock().timestamp()) + int(google.get("expires_in") or 3600),
            "email": user.email,
            "scopes": google.get("scopes") or [],
            "session_token": issue_session(user),
            "google_sub": user.google_sub,
        }

    def load_catalog() -> CostCatalog:
        if not settings["catalog"]:
            raise HTTPException(status_code=409, detail="Pricing is unavailable until an administrator publishes the cost catalog.")
        try:
            return CostCatalog.from_dict(settings["catalog"])
        except PricingUnavailable as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/v1/health")
    def health() -> dict:
        return {
            "status": "ok",
            "product": "EADL AI Gmail Cleaner API",
            "oauth_configured": bool(settings["client_secret"] and settings["oauth_client_id"]),
            "billing_configured": settings["billing_mode"] != "unconfigured",
            "billing_mode": settings["billing_mode"],
            "storage": settings["storage_name"],
            "secrets_embedded": False,
        }

    @app.post("/v1/oauth/exchange")
    def exchange(body: OAuthExchangeIn) -> dict:
        _require_oauth(settings, body.client_id)
        google = app.state.exchanger.exchange(
            code=body.code,
            verifier=body.code_verifier,
            redirect=body.redirect_uri,
            client_id=body.client_id,
            client_secret=settings["client_secret"],
        )
        if not google.get("email") or not google.get("sub"):
            raise HTTPException(status_code=401, detail="Google did not return the account identity.")
        with sessions() as db:
            user = db.scalar(select(User).where(User.google_sub == google["sub"]))
            if user is None:
                user = User(
                    id=str(uuid.uuid4()),
                    email=google["email"],
                    google_sub=google["sub"],
                    created_at=clock().isoformat(),
                )
                db.add(user)
                db.flush()
                db.add(
                    Subscription(
                        id=str(uuid.uuid4()),
                        user_id=user.id,
                        plan_name="Free",
                        allocated_bytes=0,
                        status="free",
                        amount="0.00",
                        currency="",
                        billing_period="",
                        payment_status="none",
                    )
                )
            else:
                user.email = google["email"]
            db.commit()
            db.refresh(user)
            db.expunge(user)
        audit(user.id, "oauth_exchange", "Google sign-in code was exchanged. The refresh token was not stored on the server.")
        return public_token(google, user, google.get("refresh_token") or "")

    @app.post("/v1/oauth/refresh")
    def refresh(body: OAuthRefreshIn) -> dict:
        _require_oauth(settings, body.client_id)
        google = app.state.exchanger.refresh(
            refresh_token=body.refresh_token,
            client_id=body.client_id,
            client_secret=settings["client_secret"],
        )
        with sessions() as db:
            user = db.scalar(select(User).where(User.email == google["email"]))
            if user is None:
                raise HTTPException(status_code=401, detail="Reconnect this Gmail account.")
            db.expunge(user)
        audit(user.id, "oauth_refresh", "Access was renewed. The refresh token was not written to the database.")
        refresh_token = google.get("refresh_token") or body.refresh_token
        return public_token(google, user, refresh_token)

    @app.get("/v1/subscription")
    def subscription(user: User = Depends(current_user)) -> dict:
        with sessions() as db:
            sub = db.scalar(select(Subscription).where(Subscription.user_id == user.id))
            used = _used_bytes(db, user.id)
            if sub is None:
                return _subscription_body(None, used)
            return _subscription_body(sub, used)

    @app.get("/v1/billing/quote")
    def quote(user: User = Depends(current_user)) -> dict:
        del user
        priced = quote_with_additional_gb(load_catalog())
        body = priced.to_dict()
        body["recurring"] = True
        body["consent_text"] = (
            f"You authorize EADL to charge {body['total']} {body['currency']} "
            f"per {body['billing_period']} for {body['storage_gb']} GB until you cancel. "
            f"The next renewal is {body['period_days']} days after payment."
        )
        return body

    @app.post("/v1/billing/checkout")
    def checkout(body: CheckoutIn, user: User = Depends(current_user)) -> dict:
        if not body.consent:
            raise HTTPException(status_code=400, detail="Explicit payment consent is required. You have not been charged.")
        priced = quote_with_additional_gb(load_catalog())
        if body.quote_id != priced.quote_id:
            raise HTTPException(status_code=409, detail="The price changed. Review the new amount before paying.")
        if settings["billing_mode"] == "unconfigured":
            audit(user.id, "billing_unconfigured", "Checkout was refused because no payment provider is configured.")
            raise HTTPException(status_code=503, detail="Payments are not available until an EADL administrator configures a payment provider.")
        if settings["billing_mode"] == "mock":
            event = {"id": f"mock_{uuid.uuid4().hex}", "type": "payment_succeeded", "user_id": user.id, "quote_id": priced.quote_id}
            _apply_payment(sessions, app.state, user.id, event, priced)
            audit(user.id, "billing_mock_success", "A test payment provider marked the subscription active. This is not a live charge.")
            return {"status": "succeeded", "mode": "mock", "amount": priced.to_dict()["total"], "currency": priced.currency}
        audit(user.id, "billing_stripe_pending", "Stripe checkout was requested.")
        return {"status": "pending", "mode": "stripe", "detail": "Complete payment on the provider page. The subscription activates from the signed webhook."}

    @app.post("/v1/billing/webhook")
    async def webhook(request: Request) -> dict:
        raw = await request.body()
        header = request.headers.get("X-EADL-Signature", "")
        try:
            event = verify_webhook(raw, header, settings["webhook_secret"], now=int(clock().timestamp()))
        except PermissionError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        user_id = str(event.get("user_id") or "")
        with sessions() as db:
            if db.get(User, user_id) is None:
                raise HTTPException(status_code=404, detail="Unknown customer.")
        priced = quote_with_additional_gb(load_catalog()) if event.get("type") == "payment_succeeded" else None
        created = _apply_payment(sessions, app.state, user_id, event, priced)
        audit(user_id, "billing_webhook", f"Processed {event.get('type')}. Applied={created}.")
        return {"ok": True, "applied": created}

    @app.post("/v1/archive/uploads")
    def start_upload(body: UploadIn, user: User = Depends(current_user)) -> dict:
        if not body.confirmed:
            raise HTTPException(status_code=400, detail="Upload was not confirmed.")
        with sessions() as db:
            sub = db.scalar(select(Subscription).where(Subscription.user_id == user.id))
            used = _used_bytes(db, user.id)
            if not _entitled(sub, clock()):
                raise HTTPException(status_code=402, detail="New cloud uploads are paused. Existing archives are still available to export.")
            allocated = int(sub.allocated_bytes if sub else 0)
            if used + body.size_bytes > allocated:
                raise HTTPException(status_code=402, detail="This upload is larger than the remaining cloud storage on the subscription.")
            upload_id = str(uuid.uuid4())
            object_name = f"{user.id}/{upload_id}"
            db.add(
                UploadSession(
                    id=upload_id,
                    user_id=user.id,
                    object_name=object_name,
                    filename=Path(body.filename).name,
                    mime_type=body.mime_type,
                    size_bytes=body.size_bytes,
                    sha256=body.sha256,
                    message_id=body.message_id,
                    offset=0,
                    complete=False,
                )
            )
            db.commit()
        app.state.storage.start(object_name)
        audit(user.id, "upload_started", f"Started upload for message {body.message_id}.")
        return {"upload_id": upload_id, "offset": 0}

    @app.get("/v1/archive/uploads/{upload_id}")
    def upload_status(upload_id: str, user: User = Depends(current_user)) -> dict:
        with sessions() as db:
            row = _own_upload(db, user.id, upload_id)
            return {"upload_id": row.id, "offset": row.offset, "complete": row.complete}

    @app.put("/v1/archive/uploads/{upload_id}/chunks")
    async def upload_chunk(upload_id: str, request: Request, user: User = Depends(current_user)) -> dict:
        data = await request.body()
        header = request.headers.get("Content-Range", "")
        offset = _range_start(header)
        with sessions() as db:
            row = _own_upload(db, user.id, upload_id)
            if row.complete:
                raise HTTPException(status_code=409, detail="This upload is already complete.")
            try:
                new_offset = app.state.storage.write(row.object_name, offset, data)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            row.offset = new_offset
            db.commit()
            return {"offset": new_offset}

    @app.post("/v1/archive/uploads/{upload_id}/complete")
    def complete_upload(upload_id: str, user: User = Depends(current_user)) -> dict:
        with sessions() as db:
            row = _own_upload(db, user.id, upload_id)
            if row.offset != row.size_bytes:
                raise HTTPException(status_code=409, detail="The upload is incomplete. Resume from the saved offset.")
            try:
                digest = app.state.storage.finish(row.object_name, row.sha256)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            if not app.state.storage.exists(row.object_name):
                raise HTTPException(status_code=502, detail="The object was not found after upload.")
            obj = StorageObject(
                id=str(uuid.uuid4()),
                user_id=user.id,
                object_name=row.object_name,
                filename=row.filename,
                mime_type=row.mime_type,
                size_bytes=row.size_bytes,
                sha256=digest,
                message_id=row.message_id,
                verified=True,
                created_at=clock().isoformat(),
            )
            row.complete = True
            db.add(obj)
            db.commit()
            db.refresh(obj)
            body = _object_dict(obj)
        audit(user.id, "upload_verified", f"Verified {body['filename']} sha256 {digest}.")
        return body

    @app.get("/v1/archive")
    def list_archive(user: User = Depends(current_user)) -> dict:
        with sessions() as db:
            rows = db.scalars(select(StorageObject).where(StorageObject.user_id == user.id)).all()
            return {"objects": [_object_dict(row) for row in rows]}

    @app.get("/v1/archive/{object_id}/content")
    def download(object_id: str, user: User = Depends(current_user)) -> Response:
        with sessions() as db:
            row = _own_object(db, user.id, object_id)
            data = app.state.storage.read(row.object_name)
            filename = row.filename
            mime = row.mime_type
        return Response(content=data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @app.delete("/v1/archive/{object_id}")
    def delete_object(object_id: str, confirm: bool = False, user: User = Depends(current_user)) -> dict:
        if not confirm:
            raise HTTPException(status_code=400, detail="Deletion was not confirmed. The archive was kept.")
        with sessions() as db:
            row = _own_object(db, user.id, object_id)
            app.state.storage.delete(row.object_name)
            db.delete(row)
            db.commit()
        audit(user.id, "archive_deleted", f"Customer deleted object {object_id}.")
        return {"deleted": object_id}

    @app.get("/v1/account/export")
    def export_account(user: User = Depends(current_user)) -> dict:
        with sessions() as db:
            rows = db.scalars(select(StorageObject).where(StorageObject.user_id == user.id)).all()
            sub = db.scalar(select(Subscription).where(Subscription.user_id == user.id))
            return {
                "email": user.email,
                "subscription": _subscription_body(sub, _used_bytes(db, user.id)),
                "objects": [_object_dict(row) for row in rows],
            }

    @app.post("/v1/account/close")
    def close_account(body: CloseIn, user: User = Depends(current_user)) -> dict:
        if not body.confirm or body.phrase != CLOSE_PHRASE:
            raise HTTPException(status_code=400, detail="Account closure was not confirmed. Archives were not deleted.")
        with sessions() as db:
            stored = db.get(User, user.id)
            stored.closed_at = clock().isoformat()
            db.commit()
            closed_at = stored.closed_at
        audit(user.id, "account_close_requested", "Closure was requested. Objects remain until retention elapses and deletion is confirmed again.")
        return {"closed_at": closed_at, "retention_days": settings["retention_days"], "deleted": False}

    @app.post("/v1/account/close/execute")
    def execute_close(body: ConfirmIn, user: User = Depends(current_user)) -> dict:
        if not body.confirm:
            raise HTTPException(status_code=400, detail="Deletion was not confirmed.")
        with sessions() as db:
            stored = db.get(User, user.id)
            if not stored.closed_at:
                raise HTTPException(status_code=409, detail="Request account closure before deletion.")
            if not _retention_elapsed(stored.closed_at, clock(), settings["retention_days"]):
                raise HTTPException(status_code=409, detail="The retention period has not elapsed. Archives were not deleted.")
            rows = db.scalars(select(StorageObject).where(StorageObject.user_id == user.id)).all()
            for row in rows:
                app.state.storage.delete(row.object_name)
                db.delete(row)
            db.commit()
            count = len(rows)
        audit(user.id, "account_deleted", f"Deleted {count} object(s) after retention and a second confirmation.")
        return {"deleted_objects": count}

    return app


def _settings(config: dict) -> dict:
    catalog = config.get("catalog", _catalog_from_env())
    billing_mode = config.get("billing_mode") or os.environ.get("EADL_BILLING_MODE", "unconfigured")
    if billing_mode == "mock" and os.environ.get("EADL_ALLOW_MOCK_BILLING", "") != "1" and not config.get("allow_mock"):
        billing_mode = "unconfigured"
    if config.get("allow_mock"):
        billing_mode = "mock"
    storage, storage_name = _chosen_storage(config)
    return {
        "database_url": config.get("database_url") or os.environ.get("EADL_DATABASE_URL", "sqlite:///eadl_backend.db"),
        "jwt_secret": config.get("jwt_secret") or os.environ.get("EADL_JWT_SECRET", ""),
        "client_secret": config.get("client_secret") if "client_secret" in config else os.environ.get("EADL_OAUTH_CLIENT_SECRET", ""),
        "oauth_client_id": config.get("oauth_client_id") or os.environ.get("EADL_OAUTH_CLIENT_ID", ""),
        "webhook_secret": config.get("webhook_secret") or os.environ.get("EADL_WEBHOOK_SECRET", ""),
        "catalog": catalog,
        "storage": storage,
        "storage_name": storage_name,
        "exchanger": config.get("exchanger") or GoogleExchanger(),
        "billing_mode": billing_mode,
        "retention_days": int(config.get("retention_days") or os.environ.get("EADL_RETENTION_DAYS", "30")),
        "clock": config.get("clock") or (lambda: datetime.now(timezone.utc)),
    }


def _chosen_storage(config: dict) -> tuple[object, str]:
    if config.get("storage") is not None:
        return config["storage"], str(config.get("storage_name") or "memory")
    return open_storage()


def _catalog_from_env() -> dict | None:
    path = os.environ.get("EADL_PRICE_CATALOG", "")
    if not path:
        return None
    file = Path(path)
    if not file.exists():
        return None
    return json.loads(file.read_text(encoding="utf-8"))


def _require_oauth(settings: dict, client_id: str) -> None:
    if not settings["client_secret"] or not settings["oauth_client_id"]:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured for this EADL API.")
    if client_id != settings["oauth_client_id"]:
        raise HTTPException(status_code=400, detail="The desktop client id does not match the publisher OAuth client.")


def _used_bytes(db, user_id: str) -> int:
    rows = db.scalars(select(StorageObject).where(StorageObject.user_id == user_id, StorageObject.verified.is_(True))).all()
    return sum(int(row.size_bytes) for row in rows)


def _subscription_body(sub: Subscription | None, used: int) -> dict:
    if sub is None:
        return {
            "available": True,
            "plan_name": "Free",
            "allocated_bytes": 0,
            "used_bytes": used,
            "remaining_bytes": 0,
            "amount": "0.00",
            "currency": "",
            "billing_period": "",
            "renewal_at": None,
            "payment_status": "none",
            "status": "free",
        }
    remaining = max(int(sub.allocated_bytes) - used, 0)
    return {
        "available": True,
        "plan_name": sub.plan_name,
        "allocated_bytes": int(sub.allocated_bytes),
        "used_bytes": used,
        "remaining_bytes": remaining,
        "amount": sub.amount,
        "currency": sub.currency,
        "billing_period": sub.billing_period,
        "renewal_at": sub.renewal_at,
        "payment_status": sub.payment_status,
        "status": sub.status,
    }


def _entitled(sub: Subscription | None, now: datetime) -> bool:
    if sub is None:
        return False
    if sub.status == "active":
        return True
    if sub.status == "cancelled" and sub.renewal_at:
        return now < datetime.fromisoformat(sub.renewal_at)
    return False


def _apply_payment(sessions, app_state, user_id: str, event: dict, priced) -> bool:
    with sessions() as db:
        if db.get(PaymentEvent, str(event["id"])) is not None:
            return False
        kind = str(event.get("type") or "")
        sub = db.scalar(select(Subscription).where(Subscription.user_id == user_id))
        if sub is None:
            sub = Subscription(id=str(uuid.uuid4()), user_id=user_id, plan_name="Free", allocated_bytes=0, status="free", amount="0.00", currency="", billing_period="", payment_status="none")
            db.add(sub)
        now = app_state.settings["clock"]()
        if kind == "payment_succeeded" and priced is not None:
            sub.plan_name = priced.plan_name
            sub.allocated_bytes = int(priced.storage_gb * GB)
            sub.status = "active"
            sub.amount = format(priced.total, "f")
            sub.currency = priced.currency
            sub.billing_period = priced.billing_period
            sub.renewal_at = (now + timedelta(days=priced.period_days)).isoformat()
            sub.payment_status = "paid"
            sub.quote_id = priced.quote_id
        elif kind == "payment_failed":
            sub.payment_status = "failed"
            if sub.status == "active":
                sub.status = "past_due"
        elif kind == "refund":
            sub.payment_status = "refunded"
            sub.status = "refunded"
        elif kind == "cancelled":
            sub.status = "cancelled"
            sub.payment_status = "cancelled"
        else:
            raise HTTPException(status_code=400, detail="Unsupported payment event.")
        db.add(PaymentEvent(id=str(event["id"]), user_id=user_id, event_type=kind, created_at=now.isoformat()))
        db.commit()
        return True


def _own_upload(db, user_id: str, upload_id: str) -> UploadSession:
    row = db.get(UploadSession, upload_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(status_code=404, detail="Upload not found.")
    return row


def _own_object(db, user_id: str, object_id: str) -> StorageObject:
    row = db.get(StorageObject, object_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(status_code=404, detail="Archive not found.")
    return row


def _object_dict(row: StorageObject) -> dict:
    return {
        "id": row.id,
        "filename": row.filename,
        "mime_type": row.mime_type,
        "size_bytes": row.size_bytes,
        "sha256": row.sha256,
        "message_id": row.message_id,
        "verified": row.verified,
        "created_at": row.created_at,
    }


def _range_start(header: str) -> int:
    # bytes START-END/TOTAL
    try:
        span = header.split(" ", 1)[1]
        return int(span.split("-", 1)[0])
    except (IndexError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Content-Range is required.") from exc


def _retention_elapsed(closed_at: str, now: datetime, days: int) -> bool:
    closed = datetime.fromisoformat(closed_at)
    if closed.tzinfo is None:
        closed = closed.replace(tzinfo=timezone.utc)
    return now >= closed + timedelta(days=days)


def app() -> FastAPI:
    return create_app()
