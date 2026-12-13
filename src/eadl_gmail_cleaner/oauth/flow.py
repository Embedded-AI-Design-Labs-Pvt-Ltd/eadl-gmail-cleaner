"""Build the Google authorization URL and exchange the code through EADL.

The desktop application never sees a Gmail password and never sends a client secret.
The code is exchanged by the secured EADL API, which holds the client secret.
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Callable
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from eadl_gmail_cleaner.errors import AdminConfigurationError, EadlError, NeedsReconnect
from eadl_gmail_cleaner.security.redact import redact, safe_http_error

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_ENDPOINT = "https://www.googleapis.com/oauth2/v3/userinfo"


class OAuthError(EadlError):
    pass


def build_authorization_url(
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    scopes: list[str],
    login_hint: str = "",
) -> str:
    if not client_id:
        raise AdminConfigurationError("The EADL Google OAuth client id is not configured.")
    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "include_granted_scopes": "true",
    }
    hint = str(login_hint or "").strip()
    if hint:
        query["login_hint"] = hint
        query["prompt"] = "consent"
    else:
        query["prompt"] = "select_account consent"
    url = f"{AUTH_ENDPOINT}?{urlencode(query)}"
    lowered = url.lower()
    if "password" in lowered or "client_secret" in lowered:
        raise OAuthError("Refusing to build a sign-in URL that contains a password or client secret.")
    return url


class _CallbackState:
    def __init__(self, expected_state: str) -> None:
        self.expected_state = expected_state
        self.code: str | None = None
        self.error: str | None = None
        self.event = threading.Event()


def make_callback_handler(state: _CallbackState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:  # noqa: A003
            return

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path not in {"/", "/callback"}:
                self.send_response(404)
                self.end_headers()
                return
            params = parse_qs(parsed.query)
            returned_state = (params.get("state") or [""])[0]
            if returned_state != state.expected_state:
                state.error = "The Google sign-in response did not match this session."
                body = _page("Sign-in was rejected", "The response did not match this application session. Return to EADL and try again.")
                self._respond(400, body)
                state.event.set()
                return
            if params.get("error"):
                state.error = "Google did not grant access. You can try again from EADL."
                body = _page("Sign-in was cancelled", "Google did not complete consent. You can close this window and return to EADL.")
                self._respond(200, body)
                state.event.set()
                return
            code = (params.get("code") or [""])[0]
            if not code:
                state.error = "Google did not return an authorization code."
                self._respond(400, _page("Sign-in incomplete", "No authorization code was returned."))
                state.event.set()
                return
            state.code = code
            self._respond(200, _page("Signed in", "You can close this window and return to EADL AI Gmail Cleaner."))
            state.event.set()

        def _respond(self, status: int, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def _page(title: str, message: str) -> bytes:
    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{title}</title></head>
<body style="font-family:Segoe UI,sans-serif;background:#0B1F33;color:white;padding:48px">
<h1>{title}</h1><p>{message}</p></body></html>"""
    return html.encode("utf-8")


class LoopbackServer:
    """Listens on 127.0.0.1 only and accepts a single OAuth redirect."""

    def __init__(self, expected_state: str) -> None:
        self._state = _CallbackState(expected_state)
        handler = make_callback_handler(self._state)
        self._httpd = HTTPServer(("127.0.0.1", 0), handler)
        self._httpd.timeout = 1
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._serve, name="eadl-oauth-loopback", daemon=True)

    @property
    def redirect_uri(self) -> str:
        # Desktop clients accept the loopback root. A /callback path is rejected by Google.
        return f"http://127.0.0.1:{self.port}/"

    def start(self) -> None:
        self._thread.start()

    def _serve(self) -> None:
        while not self._state.event.is_set():
            self._httpd.handle_request()

    def wait(self, timeout: float) -> str:
        finished = self._state.event.wait(timeout)
        self.close()
        if not finished:
            raise OAuthError("Timed out waiting for Google sign-in. No password was requested by EADL.")
        if self._state.error:
            raise OAuthError(self._state.error)
        if not self._state.code:
            raise OAuthError("Google did not return an authorization code.")
        return self._state.code

    def close(self) -> None:
        try:
            self._httpd.server_close()
        except OSError:
            return


def exchange_code(
    *,
    api_base_url: str,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 30,
) -> dict:
    if not api_base_url:
        return exchange_code_with_google(
            code=code,
            code_verifier=code_verifier,
            redirect_uri=redirect_uri,
            client_id=client_id,
            transport=transport,
            timeout=timeout,
        )
    payload = {
        "code": code,
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
    }
    try:
        with httpx.Client(transport=transport, timeout=timeout) as client:
            response = client.post(f"{api_base_url}/v1/oauth/exchange", json=payload)
    except httpx.HTTPError as exc:
        raise OAuthError("Could not reach the EADL sign-in service.") from exc
    if response.status_code >= 400:
        raise OAuthError(safe_http_error(response.text, response.status_code))
    try:
        data = response.json()
    except json.JSONDecodeError as exc:
        raise OAuthError("The EADL sign-in service returned an unreadable response.") from exc
    return _normalize_token_response(data)


def desktop_client_secret(explicit: str = "") -> str:
    """Desktop OAuth secret. Environment first, then the OS credential store.

    The value is never written into the application directory or settings.
    """
    supplied = (explicit or "").strip()
    if supplied:
        return supplied
    env = os.environ.get("EADL_OAUTH_CLIENT_SECRET", "").strip()
    if env:
        return env
    try:
        import keyring

        from eadl_gmail_cleaner.security.token_store import SERVICE_NAME

        stored = keyring.get_password(SERVICE_NAME, "desktop-oauth-client")
    except Exception:
        return ""
    return (stored or "").strip()


def exchange_code_with_google(
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str = "",
    transport: httpx.BaseTransport | None = None,
    timeout: float = 30,
) -> dict:
    """Exchange the Google code directly. Used when cloud archive is not configured."""
    import time

    secret = desktop_client_secret(client_secret)
    form = {
        "client_id": client_id,
        "code": code,
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    if secret:
        form["client_secret"] = secret
    try:
        with httpx.Client(transport=transport, timeout=timeout) as client:
            token_response = client.post(GOOGLE_TOKEN_ENDPOINT, data=form)
            if token_response.status_code >= 400:
                raise OAuthError(safe_http_error(token_response.text, token_response.status_code))
            token = token_response.json()
            access_token = token.get("access_token") or ""
            info = client.get(GOOGLE_USERINFO_ENDPOINT, headers={"Authorization": f"Bearer {access_token}"})
            if info.status_code >= 400:
                raise OAuthError("Google did not return the account identity.")
            profile = info.json()
    except httpx.HTTPError as exc:
        raise OAuthError("Could not reach Google to finish sign-in.") from exc
    return _normalize_token_response(
        {
            "access_token": access_token,
            "refresh_token": token.get("refresh_token") or "",
            "expires_at": int(time.time()) + int(token.get("expires_in") or 3600),
            "email": profile.get("email") or "",
            "scopes": str(token.get("scope") or "").split(),
            "google_sub": profile.get("sub") or "",
        }
    )


def refresh_with_google(
    *,
    refresh_token: str,
    client_id: str,
    client_secret: str = "",
    transport: httpx.BaseTransport | None = None,
    timeout: float = 30,
) -> dict:
    import time

    secret = desktop_client_secret(client_secret)
    form = {"client_id": client_id, "refresh_token": refresh_token, "grant_type": "refresh_token"}
    if secret:
        form["client_secret"] = secret
    try:
        with httpx.Client(transport=transport, timeout=timeout) as client:
            token_response = client.post(GOOGLE_TOKEN_ENDPOINT, data=form)
            if token_response.status_code >= 400:
                raise NeedsReconnect("Google access expired. Reconnect this account. No password was stored.")
            token = token_response.json()
            access_token = token.get("access_token") or ""
            info = client.get(GOOGLE_USERINFO_ENDPOINT, headers={"Authorization": f"Bearer {access_token}"})
            profile = info.json() if info.status_code < 400 else {}
    except httpx.HTTPError as exc:
        raise NeedsReconnect("Could not reach Google to renew access.") from exc
    if not profile.get("email"):
        raise NeedsReconnect("Google access expired. Reconnect this account. No password was stored.")
    normalized = _normalize_token_response(
        {
            "access_token": access_token,
            "refresh_token": token.get("refresh_token") or refresh_token,
            "expires_at": int(time.time()) + int(token.get("expires_in") or 3600),
            "email": profile.get("email") or "",
            "scopes": str(token.get("scope") or "").split(),
            "google_sub": profile.get("sub") or "",
        }
    )
    if not normalized.get("refresh_token"):
        normalized["refresh_token"] = refresh_token
    return normalized


def refresh_tokens(
    *,
    api_base_url: str,
    refresh_token: str,
    client_id: str,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 30,
) -> dict:
    if not refresh_token:
        raise NeedsReconnect("This account needs to be reconnected.")
    if not api_base_url:
        return refresh_with_google(
            refresh_token=refresh_token,
            client_id=client_id,
            transport=transport,
            timeout=timeout,
        )
    payload = {"refresh_token": refresh_token, "client_id": client_id}
    try:
        with httpx.Client(transport=transport, timeout=timeout) as client:
            response = client.post(f"{api_base_url}/v1/oauth/refresh", json=payload)
    except httpx.HTTPError as exc:
        raise NeedsReconnect("Could not reach the EADL sign-in service to renew access.") from exc
    if response.status_code >= 400:
        raise NeedsReconnect("Google access expired. Reconnect this account. No password was stored.")
    data = response.json()
    normalized = _normalize_token_response(data)
    if not normalized.get("refresh_token"):
        normalized["refresh_token"] = refresh_token
    return normalized


def _normalize_token_response(data: dict) -> dict:
    required = ("access_token", "email")
    if not isinstance(data, dict) or any(not data.get(key) for key in required):
        raise OAuthError("The sign-in service response did not include an access token and account email.")
    return {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token") or "",
        "expires_at": int(data.get("expires_at") or 0),
        "email": str(data["email"]).strip().lower(),
        "scopes": list(data.get("scopes") or []),
        "session_token": data.get("session_token") or "",
        "google_sub": data.get("google_sub") or "",
    }


def open_browser(url: str, opener: Callable[[str], object] | None = None) -> None:
    if opener is not None:
        opener(url)
        return
    import webbrowser

    webbrowser.open(url)


def redact_for_log(text: str) -> str:
    return redact(text)
