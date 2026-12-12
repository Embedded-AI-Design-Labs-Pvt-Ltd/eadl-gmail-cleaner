"""Desktop entry point."""

from __future__ import annotations

import sys
from pathlib import Path

from eadl_gmail_cleaner.config.paths import user_data_root
from eadl_gmail_cleaner.services.controller import Controller


def clean_mailbox() -> int:
    """Scan the active account and move suggested mail to Trash. No window is opened."""
    controller = Controller(user_data_root())
    if not controller.list_accounts():
        print("Connect the Gmail account once in the app, then run: python -m eadl_gmail_cleaner clean")
        return 1
    result = controller.run_automatic()
    print(
        f"Scanned {result['scanned']}. "
        f"Moved {result['trashed_count']} suggested message(s) to Trash "
        f"({result['trashed_bytes']} bytes). "
        f"Compressed {result['compressed_count']} attachment(s)."
    )
    return 0


def main() -> None:
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    from eadl_gmail_cleaner.ui.main_window import MainWindow
    from eadl_gmail_cleaner.ui.theme import STYLESHEET

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("EADL AI Gmail Cleaner")
    app.setOrganizationName("Embedded AI Design Labs Pvt Ltd")
    font = QFont("Segoe UI", 10)
    app.setFont(font)
    app.setStyleSheet(STYLESHEET)
    controller = Controller(user_data_root())
    window = MainWindow(controller)
    window.show()
    sys.exit(app.exec())


def main_with(controller, argv: list[str] | None = None):
    """Used by tests so they can pass a temporary controller."""
    from PySide6.QtWidgets import QApplication

    from eadl_gmail_cleaner.ui.main_window import MainWindow
    from eadl_gmail_cleaner.ui.theme import STYLESHEET

    app = QApplication.instance() or QApplication(argv or [])
    app.setStyleSheet(STYLESHEET)
    window = MainWindow(controller)
    return app, window
