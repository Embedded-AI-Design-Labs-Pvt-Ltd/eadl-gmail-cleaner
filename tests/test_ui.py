"""Smoke test for the desktop shell. It does not open a browser or call Google."""

from __future__ import annotations

from pathlib import Path

from eadl_gmail_cleaner.app import main_with
from eadl_gmail_cleaner.security.token_store import MemoryTokenStore
from eadl_gmail_cleaner.services.controller import Controller


def test_first_run_asks_for_the_address_and_keeps_the_password_on_google(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    controller = Controller(tmp_path / "data", token_store=MemoryTokenStore(), package_dir=package, scan_root=package)
    _app, window = main_with(controller)
    assert window.stack.currentWidget() is window.pages["connect"]
    window._start_connect()
    assert "gmail address" in window.connect_error.text().lower()
    window.email_input.setText("person@gmail.com")
    window._start_connect()
    text = window.connect_error.text().lower()
    assert "oauth client id is not configured" in text
    assert "secret material" not in text
    assert "password" in text
    assert controller.privacy_accepted()
    assert "password" not in window.email_input.placeholderText().lower()
    assert not hasattr(window, "password_input")
    blob = "\n".join(path.read_text(encoding="utf-8") for path in (tmp_path / "data").rglob("*.json"))
    assert "refresh_token" not in blob
