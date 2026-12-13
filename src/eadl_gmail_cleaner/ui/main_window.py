"""EADL desktop shell. Actions go through the controller; this file does not call Google directly."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
    QFileDialog,
)

from eadl_gmail_cleaner import (
    __brand__,
    __company__,
    __product__,
    __version__,
    __website__,
    copyright_lines,
)
from eadl_gmail_cleaner.errors import NeedsReconnect
from eadl_gmail_cleaner.gmail.storage_monitor import GOOGLE_ONE_PLANS_URL
from eadl_gmail_cleaner.oauth.scopes import GMAIL_ACCESS_REQUIRED, has_gmail_modify, has_permanent_delete
from eadl_gmail_cleaner.services.controller import FOLDER_CHOICES, FOLDER_QUERIES, FOLDER_TITLES
from eadl_gmail_cleaner.ui.theme import format_bytes, format_gigabytes

NAV = [
    ("Dashboard", "dashboard"),
    ("Accounts", "accounts"),
    ("Scanner", "scanner"),
    ("Large emails", "large"),
    ("Attachments", "attachments"),
    ("Cleanup", "cleanup"),
    ("Local archive", "local"),
    ("Cloud archive", "cloud"),
    ("Restore", "restore"),
    ("Storage", "storage"),
    ("Subscription", "billing"),
    ("Activity", "activity"),
    ("Settings", "settings"),
]


class _Worker(QThread):
    ok = Signal(object)
    err = Signal(str)
    progress = Signal(object)

    def __init__(self, fn) -> None:
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        try:
            self.ok.emit(self._fn())
        except Exception as exc:
            self.err.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self, controller) -> None:
        super().__init__()
        self.controller = controller
        self.setWindowTitle(f"{__brand__} Gmail Cleaner {__version__}")
        self.resize(1180, 760)
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.pages: dict[str, QWidget] = {}
        self._build_welcome()
        self._build_identity()
        self._build_connect()
        self._build_shell()
        self._route()

    def _route(self) -> None:
        if not self.controller.privacy_accepted():
            self.stack.setCurrentWidget(self.pages["welcome"])
            return
        if self.controller.owner_profile() is None:
            self.stack.setCurrentWidget(self.pages["identity"])
            return
        if not self.controller.list_accounts():
            self.stack.setCurrentWidget(self.pages["connect"])
            return
        account = self.controller.active_account() or {}
        if account and not has_gmail_modify(account.get("scopes")):
            self.email_input.setText(account.get("email") or "")
            self.connect_error.setText(GMAIL_ACCESS_REQUIRED)
            self.stack.setCurrentWidget(self.pages["connect"])
            return
        self.stack.setCurrentWidget(self.pages["shell"])
        self._show_feature("dashboard")

    def _build_welcome(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(48, 36, 48, 36)
        layout.addWidget(self._title(__product__))
        layout.addWidget(QLabel(f"{__company__}  ·  Version {__version__}"))
        notice = QLabel("<br>".join(copyright_lines()))
        notice.setObjectName("muted")
        notice.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(notice)
        intro = QLabel(
            "Clean a Gmail mailbox with Google's own sign-in. Review what will move to Trash, "
            "archive large attachments only when you say so, and keep each mailbox separate."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        notice = QTextBrowser()
        notice.setPlainText(self.controller.privacy_text())
        layout.addWidget(notice, stretch=1)
        self.privacy_box = QCheckBox("I have read the privacy notice.")
        layout.addWidget(self.privacy_box)
        self.welcome_error = QLabel("")
        self.welcome_error.setObjectName("error")
        layout.addWidget(self.welcome_error)
        button = QPushButton("Continue")
        button.setObjectName("primary")
        button.clicked.connect(self._accept_privacy)
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        link = QPushButton("embedailabs.com")
        link.setObjectName("secondary")
        link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(__website__)))
        layout.addWidget(link, alignment=Qt.AlignmentFlag.AlignLeft)
        self.pages["welcome"] = page
        self.stack.addWidget(page)

    def _accept_privacy(self) -> None:
        if not self.privacy_box.isChecked():
            self.welcome_error.setText("Please accept the privacy notice to continue.")
            return
        self.controller.accept_privacy()
        self._route()

    def _build_identity(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(48, 36, 48, 36)
        layout.addWidget(self._title("Gmail account details"))
        layout.addWidget(self._muted(
            "Enter the date of birth and the mobile number registered with Gmail. "
            "They stay on this computer. Google does not provide a search of every Gmail address from those details. "
            "On the next page, leave the address blank and continue. Google's page lists the Gmail accounts already signed in on this computer. "
            "Pick each one, up to 10. The dashboard then shows that address, its message count, and its storage size."
        ))
        form = QFormLayout()
        self.dob_input = QLineEdit()
        self.dob_input.setPlaceholderText("YYYY-MM-DD")
        self.mobile_input = QLineEdit()
        self.mobile_input.setPlaceholderText("Mobile number")
        self.mobile_input.returnPressed.connect(self._save_identity)
        form.addRow("Date of birth", self.dob_input)
        form.addRow("Mobile number", self.mobile_input)
        layout.addLayout(form)
        self.identity_error = QLabel("")
        self.identity_error.setWordWrap(True)
        self.identity_error.setObjectName("error")
        layout.addWidget(self.identity_error)
        button = QPushButton("Show my Gmail accounts")
        button.setObjectName("primary")
        button.clicked.connect(self._save_identity)
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        self.pages["identity"] = page
        self.stack.addWidget(page)

    def _save_identity(self) -> None:
        try:
            self.controller.save_owner_profile(self.dob_input.text(), self.mobile_input.text())
        except ValueError as exc:
            self.identity_error.setText(str(exc))
            return
        self.identity_error.setText("")
        self.dob_input.clear()
        self.mobile_input.clear()
        self._route()

    def _build_connect(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(48, 36, 48, 36)
        layout.addWidget(self._title("Connect Gmail"))
        layout.addWidget(self._muted(
            "Leave the address blank to open Google's account list, then pick one Gmail account. "
            "Repeat with Add Gmail account for each mailbox, up to 10. "
            "You can also type one address if you want Google to open that account directly. "
            "The password stays on Google's page. After each sign-in, this app reads that account's message count and storage size."
        ))
        self.email_input = QLineEdit()
        self.email_input.setPlaceholderText("Leave blank to choose from Google's account list")
        self.email_input.returnPressed.connect(self._start_connect)
        layout.addWidget(self.email_input)
        self.connect_error = QLabel("")
        self.connect_error.setWordWrap(True)
        self.connect_error.setObjectName("error")
        layout.addWidget(self.connect_error)
        row = QHBoxLayout()
        self.connect_button = QPushButton("Continue with Google")
        self.connect_button.setObjectName("primary")
        self.connect_button.clicked.connect(self._start_connect)
        row.addWidget(self.connect_button)
        back = QPushButton("Back")
        back.setObjectName("secondary")
        back.clicked.connect(self._leave_connect)
        row.addWidget(back)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        self.pages["connect"] = page
        self.stack.addWidget(page)

    def _leave_connect(self) -> None:
        if self.controller.list_accounts():
            self.stack.setCurrentWidget(self.pages["shell"])
            return
        if self.controller.owner_profile() is not None:
            self.stack.setCurrentWidget(self.pages["identity"])
            return
        self.stack.setCurrentWidget(self.pages["welcome"])

    def _start_connect(self) -> None:
        email = self.email_input.text().strip()
        if not self.controller.privacy_accepted():
            self.controller.accept_privacy()
        status = self.controller.startup_status()
        if not status.ok:
            self.connect_error.setText(
                " ".join(status.problems)
                or "Google sign-in is not available in this installation yet. Your Gmail password is not used here."
            )
            return
        self.connect_button.setEnabled(False)
        self.connect_error.setText("Opening Google. Pick a Gmail account and enter the password on Google's page.")
        self._worker = _Worker(lambda: self.controller.connect_google(email, purpose="accounts"))
        self._worker.ok.connect(self._connected)
        self._worker.err.connect(self._connect_failed)
        self._worker.start()

    def _connected(self, _account) -> None:
        self.connect_button.setEnabled(True)
        self.connect_error.setText("")
        self._route()
        self._refresh_accounts()
        self._show_feature("dashboard")
        self.auto_note.setText("Reading message counts and storage size for every connected Gmail account…")
        self._roster_autoscan_started = True
        self._scan_roster()

    def _automatic_done(self, result: dict) -> None:
        self.auto_note.setText(
            f"Scanned {result['scanned']} messages. "
            f"Moved {result.get('trashed_count', 0)} suggested message(s) to Trash "
            f"({format_bytes(result.get('trashed_bytes', 0))}). "
            f"Compressed {result['compressed_count']} attachment(s) on this computer "
            f"({format_bytes(result['compressed_bytes'])}). "
            f"{self._cloud_sentence(result)} "
            f"{result['gmail_space']}"
        )
        self._refresh_dashboard()

    def _cloud_sentence(self, result: dict) -> str:
        if int(result.get("uploaded_count") or 0) > 0:
            return f"Stored {result['uploaded_count']} compressed file(s) in cloud storage under the subscription."
        if result.get("cloud") == "included":
            return "Cloud storage is included in the subscription."
        return "A subscription is required before cloud space is used."

    def _connect_failed(self, message: str) -> None:
        self.connect_button.setEnabled(True)
        self.connect_error.setText(message)

    def _build_shell(self) -> None:
        shell = QWidget()
        row = QHBoxLayout(shell)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(280)
        side = QVBoxLayout(sidebar)
        logo = QLabel()
        logo.setPixmap(self._company_logo(188))
        side.addWidget(logo)
        brand = QLabel(__brand__)
        brand.setObjectName("brand")
        brand.setWordWrap(True)
        side.addWidget(brand)
        sub = QLabel(f"Version {__version__}")
        sub.setObjectName("brandSub")
        side.addWidget(sub)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        nav_host = QWidget()
        nav_layout = QVBoxLayout(nav_host)
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(2)
        for index, (label, key) in enumerate(NAV):
            button = QPushButton(label)
            button.setObjectName("nav")
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, name=key: self._show_feature(name))
            self.nav_group.addButton(button, index)
            nav_layout.addWidget(button)
        nav_layout.addStretch(1)
        nav_host.setStyleSheet("background: #0B1F33;")
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setFrameShape(QFrame.Shape.NoFrame)
        scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroller.setStyleSheet("QScrollArea { background: #0B1F33; border: none; }")
        scroller.setWidget(nav_host)
        scroller.viewport().setStyleSheet("background: #0B1F33;")
        side.addWidget(scroller, stretch=1)
        row.addWidget(sidebar)
        self.feature_stack = QStackedWidget()
        row.addWidget(self.feature_stack, stretch=1)
        self.feature_pages = {}
        builders = [
            self._page_dashboard,
            self._page_accounts,
            self._page_scanner,
            self._page_large,
            self._page_attachments,
            self._page_cleanup,
            self._page_local,
            self._page_cloud,
            self._page_restore,
            self._page_storage,
            self._page_billing,
            self._page_activity,
            self._page_settings,
        ]
        for key, builder in zip((item[1] for item in NAV), builders):
            widget = builder()
            self.feature_pages[key] = widget
            self.feature_stack.addWidget(widget)
        self.pages["shell"] = shell
        self.stack.addWidget(shell)

    def _show_feature(self, key: str) -> None:
        self.stack.setCurrentWidget(self.pages["shell"])
        self.feature_stack.setCurrentWidget(self.feature_pages[key])
        index = [item[1] for item in NAV].index(key)
        button = self.nav_group.button(index)
        if button:
            button.setChecked(True)
        refresh = getattr(self, f"_refresh_{key}", None)
        if refresh:
            refresh()

    def _page_dashboard(self) -> QWidget:
        page, layout = self._feature("Dashboard")
        layout.insertWidget(0, self._company_banner())
        self.dash_grid = QGridLayout()
        layout.addLayout(self.dash_grid)
        self.dash_cards = {}
        labels = [
            ("accounts", "Connected accounts"),
            ("scanned", "Emails scanned"),
            ("savings", "Saved size"),
            ("local", "Local archive"),
            ("cloud", "Cloud archive"),
            ("gmail", "Gmail storage"),
            ("inbox", "Inbox"),
            ("plan", "Subscription"),
            ("removed", "Permanently removed"),
        ]
        for index, (key, title) in enumerate(labels):
            card, value = self._card(title, "—")
            self.dash_cards[key] = value
            self.dash_grid.addWidget(card, index // 3, index % 3)
        layout.addWidget(self._title("Gmail accounts"))
        self.roster_status = QLabel("Up to 10 Gmail accounts connected on this computer.")
        self.roster_status.setWordWrap(True)
        layout.addWidget(self.roster_status)
        self.gmail_table = self._table(["Email", "Messages", "Storage"])
        self.gmail_table.setMaximumHeight(280)
        layout.addWidget(self.gmail_table)
        roster_row = QHBoxLayout()
        for label, slot, primary in (
            ("Scan account sizes", self._scan_roster, False),
            ("Use selected Gmail", self._use_selected_gmail, True),
            ("Deeper scan selected", self._open_deeper_scan, False),
            ("Add Gmail account", self._add_account, False),
        ):
            button = QPushButton(label)
            button.setObjectName("primary" if primary else "secondary")
            button.clicked.connect(slot)
            roster_row.addWidget(button)
        layout.addLayout(roster_row)
        self.auto_note = QLabel(
            "One click moves spam, promotions, social, and forums mail to Trash, "
            "keeps a copy on this computer and in the demo cloud, and applies an EADL space offer linked to your Google plan. "
            "Starred, important, primary, purchases, and updates stay. Nothing is permanently deleted, and no card is charged."
        )
        self.auto_note.setWordWrap(True)
        layout.addWidget(self.auto_note)
        clean = QPushButton("One click")
        clean.setObjectName("primary")
        clean.clicked.connect(self._one_click)
        layout.addWidget(clean, alignment=Qt.AlignmentFlag.AlignLeft)
        free = QPushButton("Free Gmail space")
        free.setObjectName("secondary")
        free.clicked.connect(self._free_gmail_space)
        layout.addWidget(free, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self._title("Removed from Gmail"))
        self.removed_status = QLabel("Nothing has been permanently deleted from this Gmail account yet.")
        self.removed_status.setWordWrap(True)
        layout.addWidget(self.removed_status)
        self.removed_table = self._table(["Content", "Size"])
        self.removed_table.setMaximumHeight(240)
        layout.addWidget(self.removed_table)
        layout.addStretch(1)
        return self._scroll(page)

    def _refresh_dashboard(self) -> None:
        data = self.controller.dashboard()
        self.dash_cards["accounts"].setText(str(data["accounts"]))
        self.dash_cards["scanned"].setText(f"{int(data['scanned']):,}")
        self.dash_cards["savings"].setText(format_gigabytes(int(data.get("saved_bytes") or 0)))
        self.dash_cards["local"].setText(format_bytes(data["local_archive_bytes"]))
        cloud = data["cloud_archive"]
        if isinstance(cloud, str) and cloud.isdigit():
            cloud = format_bytes(int(cloud))
        self.dash_cards["cloud"].setText(str(cloud))
        self.dash_cards["gmail"].setText(self._gmail_storage_text(data))
        self.dash_cards["inbox"].setText(self._inbox_size_text(data))
        self.dash_cards["plan"].setText(str(data["subscription"])[:180])
        self._paint_removed(data.get("removed") or {})
        roster = self._roster_or_empty()
        self._paint_roster(roster)
        pending = [
            item
            for item in roster.get("accounts") or []
            if item.get("messages") is None or item.get("size_bytes") is None
        ]
        if pending and not getattr(self, "_roster_autoscan_started", False):
            self._roster_autoscan_started = True
            self._scan_roster()

    def _paint_removed(self, removed: dict) -> None:
        if not hasattr(self, "removed_table"):
            return
        latest = removed.get("latest") if isinstance(removed.get("latest"), dict) else None
        total = int(removed.get("total_bytes") or 0)
        self.dash_cards["removed"].setText(format_bytes(total))
        if not latest or not latest.get("items"):
            self.removed_status.setText("Nothing has been permanently deleted from this Gmail account yet.")
            self._fill(self.removed_table, [])
            return
        kind = str(latest.get("kind") or "mail")
        removed_size = format_gigabytes(int(latest.get("bytes") or 0), estimated=bool(latest.get("estimated")))
        removed_count = int(latest.get("count") or 0)
        if latest.get("complete"):
            total_now = latest.get("total_size_bytes")
            if total_now is None:
                total_text = "not measured yet"
            elif latest.get("total_limit_bytes"):
                total_text = f"{format_gigabytes(int(total_now))} of {format_gigabytes(int(latest['total_limit_bytes']))}"
            else:
                total_text = format_gigabytes(int(total_now))
            self.removed_status.setText(
                f"{kind.capitalize()} cleaned completely. "
                f"Removed {removed_count:,} message(s). Saved size {removed_size}. "
                f"Total size now {total_text}. "
                f"Total permanently removed: {format_gigabytes(total)}. "
                "They are not in Trash and cannot be restored."
            )
        else:
            self.removed_status.setText(
                f"Latest removal: {removed_count} {kind} item(s), {removed_size}. "
                f"Total permanently removed: {format_bytes(total)}. "
                "They are not in Trash and cannot be restored."
            )
        self._fill(
            self.removed_table,
            [
                [str(item.get("content") or ""), format_bytes(int(item.get("size_bytes") or 0))]
                for item in latest.get("items") or []
            ],
        )

    def _roster_or_empty(self) -> dict:
        try:
            return self.controller.account_roster()
        except Exception as exc:
            return {"accounts": [], "limit": 10, "shown": 0, "error": str(exc)}

    def _paint_roster(self, data: dict) -> None:
        if not hasattr(self, "gmail_table"):
            return
        if data.get("error"):
            self.roster_status.setText(data["error"])
        else:
            more = ""
            if data["shown"] < data["limit"]:
                more = " Choose Add Gmail account and pick each remaining mailbox on Google's page."
            self.roster_status.setText(
                f"Showing {data['shown']} of up to {data['limit']} Gmail accounts signed in on this computer. "
                "Select one to scan and clean it the same way as the rest of the app."
                + more
            )
        rows = []
        for item in data.get("accounts") or []:
            messages = "—" if item.get("messages") is None else f"{int(item['messages']):,}"
            size = item.get("size_bytes")
            if size is None:
                size_text = "Not measured"
            elif item.get("limit_bytes"):
                size_text = f"{format_bytes(size)} of {format_bytes(item['limit_bytes'])}"
            else:
                size_text = format_bytes(size)
            rows.append([item["email"], messages, size_text])
        self._fill(self.gmail_table, rows)

    def _selected_gmail(self) -> str | None:
        if not hasattr(self, "gmail_table"):
            return None
        row = self.gmail_table.currentRow()
        if row < 0:
            return None
        item = self.gmail_table.item(row, 0)
        return item.text() if item else None

    def _scan_roster(self) -> None:
        self.roster_status.setText("Reading message counts and storage size for every connected Gmail account…")
        self._roster_worker = _Worker(lambda: self.controller.account_roster(measure=True))
        self._roster_worker.ok.connect(self._paint_roster)
        self._roster_worker.err.connect(lambda message: self.roster_status.setText(message))
        self._roster_worker.start()

    def _use_selected_gmail(self) -> None:
        email = self._selected_gmail()
        if not email:
            self.roster_status.setText("Select a Gmail account in the list.")
            return
        self.controller.switch_account(email)
        self._refresh_dashboard()
        self.roster_status.setText(f"{email} is the active Gmail account. Continue with Scanner, Cleanup, or One click.")

    def _open_deeper_scan(self) -> None:
        email = self._selected_gmail()
        if not email:
            self.roster_status.setText("Select a Gmail account, then open the deeper scan.")
            return
        self.controller.switch_account(email)
        self._defer_scan = True
        self._show_feature("scanner")
        self._defer_scan = False
        self._run_deeper(continue_scan=False)

    def _inbox_size_text(self, data: dict) -> str:
        used = data.get("inbox_bytes")
        if used is None:
            return "Not measured"
        count = data.get("inbox_count")
        size = format_gigabytes(used, estimated=bool(data.get("inbox_estimated")))
        if count is None:
            return size
        return f"{size} · {int(count):,}"

    def _gmail_storage_text(self, data: dict) -> str:
        used = data.get("gmail_used_bytes")
        limit = data.get("gmail_limit_bytes")
        messages = data.get("gmail_messages")
        if used is not None and limit:
            return f"{format_bytes(used)} of {format_bytes(limit)}"
        if used is not None:
            return format_bytes(used)
        if messages:
            return f"{int(messages):,} messages"
        return "Scan to view"

    def _one_click(self) -> None:
        account = self.controller.active_account()
        if not account:
            self.auto_note.setText("Connect a Gmail account first. Google asks for the password in the browser.")
            return
        if not has_gmail_modify(account.get("scopes")):
            self.email_input.setText(account.get("email") or "")
            self.connect_error.setText(GMAIL_ACCESS_REQUIRED)
            self.stack.setCurrentWidget(self.pages["connect"])
            return
        answer = QMessageBox.question(
            self,
            "One click",
            "Move up to 40 spam, promotions, social, and forums messages to Trash, "
            "keep a copy on this computer and in the demo cloud, and apply the EADL space offer. "
            "Starred, important, primary, purchases, and updates stay. "
            "Nothing is permanently deleted, and no card is charged.\n\nContinue?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.auto_note.setText("Cleaning suggested mail, saving copies, and preparing the space offer…")
        self._worker = _Worker(lambda: self.controller.one_click(confirmed=True))
        self._worker.ok.connect(self._one_click_done)
        self._worker.err.connect(lambda message: self.auto_note.setText(message))
        self._worker.start()

    def _one_click_done(self, result: dict) -> None:
        offer = result.get("offer") or {}
        text = (
            f"Moved {result.get('trashed_count', 0)} suggested message(s) to Trash. "
            f"New files on this computer: {result.get('archived_now', 0)}. "
            f"Copied into the demo cloud: {result.get('cloud_copied', 0)}. "
            f"{offer.get('detail', '')}"
        )
        self.auto_note.setText(text)
        self._refresh_dashboard()
        QMessageBox.information(self, "One click", text)

    def _run_automatic_clean(self) -> None:
        account = self.controller.active_account()
        if not account:
            self.auto_note.setText("Connect a Gmail account first. Google asks for the password in the browser.")
            return
        if not has_gmail_modify(account.get("scopes")):
            self.email_input.setText(account.get("email") or "")
            self.connect_error.setText(GMAIL_ACCESS_REQUIRED)
            self.stack.setCurrentWidget(self.pages["connect"])
            return
        self.auto_note.setText("Scanning and moving suggested mail to Trash…")
        self._worker = _Worker(lambda: self.controller.run_automatic())
        self._worker.ok.connect(self._automatic_done)
        self._worker.err.connect(lambda message: self.auto_note.setText(message))
        self._worker.start()

    def _free_gmail_space(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        answer = QMessageBox.question(
            self,
            "Free Gmail space",
            "Move the archived messages to Gmail Trash? The compressed copies stay on this computer. Nothing is permanently deleted.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = self.controller.free_gmail_space(confirmed=True)
        except Exception as exc:
            QMessageBox.warning(self, "Free Gmail space", str(exc))
            return
        QMessageBox.information(self, "Free Gmail space", f"Moved {len(result['trashed'])} message(s) to Trash.")

    def _page_accounts(self) -> QWidget:
        page, layout = self._feature("Gmail accounts")
        layout.addWidget(self._muted("Up to 10 accounts. Each scan, token, and archive stays with that account."))
        self.account_table = self._table(["Email", "Status", "Last scan"])
        layout.addWidget(self.account_table)
        row = QHBoxLayout()
        for label, slot in (
            ("Add Gmail account", self._add_account),
            ("Switch to selected", self._switch_selected),
            ("Reconnect selected", self._reconnect_selected),
            ("Remove selected", self._remove_selected),
        ):
            button = QPushButton(label)
            button.setObjectName("secondary" if label != "Add Gmail account" else "primary")
            button.clicked.connect(slot)
            row.addWidget(button)
        layout.addLayout(row)
        return page

    def _refresh_accounts(self) -> None:
        if not hasattr(self, "account_table"):
            return
        rows = self.controller.list_accounts()
        self._fill(self.account_table, [[item["email"], item["status"], item.get("last_scan_at") or ""] for item in rows])

    def _selected_email(self) -> str | None:
        row = self.account_table.currentRow()
        if row < 0:
            return self.controller.dashboard().get("active_email")
        item = self.account_table.item(row, 0)
        return item.text() if item else None

    def _add_account(self) -> None:
        if len(self.controller.list_accounts()) >= 10:
            self.roster_status.setText("Ten Gmail accounts are already connected. Remove one before adding another.")
            return
        self.email_input.clear()
        self.connect_error.setText("")
        self.stack.setCurrentWidget(self.pages["connect"])

    def _switch_selected(self) -> None:
        email = self._selected_email()
        if email:
            self.controller.switch_account(email)
            self._refresh_accounts()

    def _reconnect_selected(self) -> None:
        email = self._selected_email()
        if not email:
            return
        self.email_input.setText(email)
        self.stack.setCurrentWidget(self.pages["connect"])

    def _remove_selected(self) -> None:
        email = self._selected_email()
        if not email:
            return
        answer = QMessageBox.question(self, "Remove account", f"Remove {email} from this device? Its saved sign-in token will be deleted.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.controller.remove_account(email)
        self._refresh_accounts()
        self._route()

    def _page_scanner(self) -> QWidget:
        page, layout = self._feature("Email category scanner")
        self.scan_progress = QProgressBar()
        self.scan_progress.setRange(0, 100)
        self.scan_progress.setValue(0)
        self.scan_progress.setFormat("%p%")
        self.scan_status = QLabel("Scan has not been started.")
        self.scan_status.setWordWrap(True)
        self._scan_running = False
        self._scan_overview = None
        layout.addWidget(self.scan_status)
        layout.addWidget(self.scan_progress)
        self.scan_table = self._scanner_table(["Category", "Messages", "Size", "Size impact"])
        layout.addWidget(self.scan_table)
        self.filter_table = self._scanner_table(["Filter", "Messages", "Size", "Size impact"])
        layout.addWidget(self.filter_table)
        layout.addWidget(self._title("Inbox folders"))
        self.inbox_table = self._scanner_table(["Folder", "Messages", "Size", "Size impact"])
        self.inbox_table.setMaximumHeight(180)
        layout.addWidget(self.inbox_table)
        layout.addWidget(self._title("Mailbox folders"))
        self.mailbox_table = self._scanner_table(["Folder", "Messages", "Size", "Size impact"])
        self.mailbox_table.setMaximumHeight(360)
        layout.addWidget(self.mailbox_table)
        layout.addWidget(self._title("Your folders"))
        self.user_folder_table = self._scanner_table(["Folder", "Messages", "Size", "Size impact"])
        self.user_folder_table.setMaximumHeight(180)
        layout.addWidget(self.user_folder_table)
        button = QPushButton("Scan active account")
        button.setObjectName("primary")
        button.clicked.connect(self._run_scan)
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self._muted(
            "Scan active account shows a percent. At 100% the report shows the new sizes and the size impact since the previous scan. "
            "Messages that remain can be ticked, then deleted or moved. "
            "Choose a folder and scan it. Select all ticks the messages on this page. "
            "Permanently delete asks Yes or No. Yes erases the messages in that folder. The folder stays, and its size becomes 0. "
            "Erase listed folders does this for Inbox, Drafts, Sent, Trash, Important, Spam, Starred, Scheduled, All Mail, "
            "the scanned folders, and folders you created. The messages do not go to Trash and cannot be restored."
        ))
        self.folder_choice = QComboBox()
        for label, key in FOLDER_CHOICES:
            self.folder_choice.addItem(label, key)
        layout.addWidget(self.folder_choice)
        self.state_status = QLabel("Choose a folder and scan it.")
        self.state_status.setWordWrap(True)
        self.folder_progress = QProgressBar()
        self.folder_progress.setRange(0, 100)
        self.folder_progress.setValue(0)
        self.folder_progress.setFormat("%p%")
        self.folder_progress.setVisible(False)
        self._state_rows = []
        self._state_kind = ""
        self._state_folder_selected = ""
        self._folder_preview = None
        layout.addWidget(self.state_status)
        layout.addWidget(self.folder_progress)
        self.state_table = self._table(["", "Subject", "Sender", "Size", "Id"])
        layout.addWidget(self.state_table)
        state_row = QHBoxLayout()
        for label, slot, primary in (
            ("Scan folder", lambda: self._run_read_state(self._chosen_folder(), continue_scan=False), True),
            ("More", lambda: self._run_read_state(self._state_kind or self._chosen_folder(), continue_scan=True), False),
            ("Select all", self._select_complete_folder, False),
            ("Move folder to Trash", self._move_complete_folder, False),
            ("Move folder to this computer", self._move_folder_local, False),
            ("Permanently delete", self._delete_read_state, False),
        ):
            state_button = QPushButton(label)
            state_button.setObjectName("primary" if primary else "secondary")
            state_button.clicked.connect(slot)
            state_row.addWidget(state_button)
        layout.addLayout(state_row)
        selected_row = QHBoxLayout()
        for label, slot in (
            ("Delete selected", self._delete_selected_messages),
            ("Move selected to Trash", self._move_selected_to_trash),
            ("Move selected to this computer", self._move_selected_to_computer),
        ):
            selected_button = QPushButton(label)
            selected_button.setObjectName("secondary")
            selected_button.clicked.connect(slot)
            selected_row.addWidget(selected_button)
        layout.addLayout(selected_row)
        erase_listed = QPushButton("Erase listed folders")
        erase_listed.setObjectName("primary")
        erase_listed.clicked.connect(self._erase_listed_folders)
        layout.addWidget(erase_listed, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self._muted(
            "Deeper scan lists message ids and sizes for the active Gmail account, one page at a time. "
            "Select rows, then open them in Cleanup."
        ))
        self.deeper_status = QLabel("Deeper scan has not been started.")
        self.deeper_status.setWordWrap(True)
        layout.addWidget(self.deeper_status)
        self.deeper_report = self._table(["Folder", "Messages", "Size"])
        self.deeper_report.setMaximumHeight(260)
        layout.addWidget(self.deeper_report)
        self.deeper_table = self._table(["", "Subject", "Size", "Id"])
        layout.addWidget(self.deeper_table)
        deeper_row = QHBoxLayout()
        start = QPushButton("Deeper scan")
        start.setObjectName("primary")
        start.clicked.connect(lambda: self._run_deeper(continue_scan=False))
        more = QPushButton("More message ids")
        more.setObjectName("secondary")
        more.clicked.connect(lambda: self._run_deeper(continue_scan=True))
        clean = QPushButton("Clean selected")
        clean.setObjectName("secondary")
        clean.clicked.connect(self._clean_deeper)
        wipe_unread = QPushButton("Delete all unread")
        wipe_unread.setObjectName("secondary")
        wipe_unread.clicked.connect(lambda: self._delete_reported_folder("unread"))
        wipe_read = QPushButton("Delete all read")
        wipe_read.setObjectName("secondary")
        wipe_read.clicked.connect(lambda: self._delete_reported_folder("read"))
        deeper_row.addWidget(start)
        deeper_row.addWidget(more)
        deeper_row.addWidget(wipe_unread)
        deeper_row.addWidget(wipe_read)
        deeper_row.addWidget(clean)
        layout.addLayout(deeper_row)
        return self._scroll(page)

    def _refresh_scanner(self) -> None:
        if self._scan_running:
            return
        active = self.controller.active_account()
        if not active:
            return
        saved = self.controller.last_overview(active["email"])
        if saved:
            self._scan_overview = saved
            self._paint_scan(saved)
            self._load_user_folders()
            return
        report = self.controller.last_report(active["email"])
        if report is not None:
            data = report.to_dict()
            data["sizes_measured"] = True
            data["note"] = (
                f"{data['scanned']} messages · {format_bytes(data['total_bytes'])} · "
                f"{data['attachment_count']} attachments · {len(data['errors'])} errors"
            )
            self._paint_scan(data)
            self._load_user_folders()
            return
        if not self._scan_running and not getattr(self, "_defer_scan", False):
            self._run_scan()
        self._load_user_folders()

    def _load_user_folders(self) -> None:
        if getattr(self, "_user_folder_running", False):
            return
        active = self.controller.active_account()
        if not active:
            return
        self._user_folder_running = True
        email = active["email"]

        def finished(_rows) -> None:
            self._user_folder_running = False
            saved = self.controller.last_overview(email)
            if isinstance(saved, dict):
                self._scan_overview = saved
                self._paint_scan(saved)

        def failed(_message: str) -> None:
            self._user_folder_running = False

        self._user_folder_worker = _Worker(lambda: self.controller.refresh_user_folders(email))
        self._user_folder_worker.ok.connect(finished)
        self._user_folder_worker.err.connect(failed)
        self._user_folder_worker.start()

    def _paint_scan(self, data: dict) -> None:
        note = data.get("note") or f"{data.get('scanned', 0)} messages"
        impact = data.get("size_impact_bytes")
        if impact is None:
            impact_text = ""
        elif int(impact) > 0:
            impact_text = f" Size impact: {format_bytes(int(impact))} smaller than the previous scan."
        elif int(impact) < 0:
            impact_text = f" Size impact: {format_bytes(abs(int(impact)))} larger than the previous scan."
        else:
            impact_text = " Size impact: 0 B."
        self.scan_status.setText(f"{note}{impact_text}")

        def size_cell(stat: dict) -> str:
            if stat.get("bytes") is None:
                return str(stat.get("error") or "Not measured")
            text = format_bytes(stat["bytes"])
            if stat.get("estimated"):
                return f"~{text}"
            return text

        def impact_cell(stat: dict) -> str:
            value = stat.get("impact_bytes")
            if value is None:
                return "—"
            amount = int(value)
            if amount == 0:
                return "0 B"
            if amount > 0:
                return f"−{format_bytes(amount)}"
            return f"+{format_bytes(abs(amount))}"

        self._fill(
            self.scan_table,
            [
                [name, f"{int(stat['count']):,}", size_cell(stat), impact_cell(stat)]
                for name, stat in data["categories"].items()
            ],
        )
        filter_labels = {
            "unread": "Unread",
            "read": "Read",
            "large_message": "Large emails",
            "large_attachment": "Large attachments",
        }

        def filter_label(name: str, stat: dict) -> str:
            label = filter_labels.get(name, name)
            floor = stat.get("minimum_bytes")
            if name in ("large_message", "large_attachment") and floor:
                return f"{label} over {format_bytes(floor)}"
            return label

        self._fill(
            self.filter_table,
            [
                [filter_label(name, stat), f"{int(stat['count']):,}", size_cell(stat), impact_cell(stat)]
                for name, stat in data["filters"].items()
            ],
        )
        folder_rows = []
        for key, label in (
            ("updates", "Updates"),
            ("promotions", "Promotions"),
            ("purchases", "Purchases"),
        ):
            stat = (data.get("categories") or {}).get(key) or {"count": 0, "bytes": None}
            folder_rows.append([label, f"{int(stat.get('count') or 0):,}", size_cell(stat), impact_cell(stat)])
        inbox = data.get("inbox") if isinstance(data.get("inbox"), dict) else {"count": 0, "bytes": None}
        folder_rows.append(["Inbox", f"{int(inbox.get('count') or 0):,}", size_cell(inbox), impact_cell(inbox)])
        if hasattr(self, "inbox_table"):
            self._fill(self.inbox_table, folder_rows)
        if not hasattr(self, "user_folder_table"):
            return
        user_rows = []
        for item in data.get("user_folders") or []:
            user_rows.append(
                [
                    item.get("name") or "Folder",
                    f"{int(item.get('count') or 0):,}",
                    size_cell(item),
                    impact_cell(item),
                ]
            )
        if hasattr(self, "user_folder_table"):
            self._fill(self.user_folder_table, user_rows)
        self._paint_mailbox_folders(data, size_cell, impact_cell)
        self._fill_folder_choice(data)

    def _paint_mailbox_folders(self, data: dict, size_cell, impact_cell=None) -> None:
        if not hasattr(self, "mailbox_table"):
            return
        mailboxes = data.get("mailboxes") if isinstance(data.get("mailboxes"), dict) else {}
        categories = data.get("categories") if isinstance(data.get("categories"), dict) else {}
        inbox = data.get("inbox") if isinstance(data.get("inbox"), dict) else {}
        rows = []
        for key in ("inbox", "drafts", "sent", "trash", "important", "spam", "starred", "scheduled", "all"):
            stat = mailboxes.get(key) if isinstance(mailboxes.get(key), dict) else {}
            if key == "inbox" and stat.get("bytes") is None and inbox:
                stat = {**inbox, "count": stat.get("count", inbox.get("count"))}
            if key in {"trash", "spam"} and stat.get("bytes") is None and isinstance(categories.get(key), dict):
                stat = {**categories[key], "count": stat.get("count", categories[key].get("count"))}
            if not stat:
                stat = {"count": 0, "bytes": None}
            impact = impact_cell(stat) if impact_cell else "—"
            rows.append([FOLDER_TITLES.get(key, key), f"{int(stat.get('count') or 0):,}", size_cell(stat), impact])
        self._fill(self.mailbox_table, rows)

    def _reload_folder_sizes(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        saved = self.controller.last_overview(active["email"])
        if isinstance(saved, dict):
            self._scan_overview = saved
            self._paint_scan(saved)

    def _run_scan(self, *, open_dashboard: bool = False) -> None:
        if self._scan_running:
            return
        self._scan_running = True
        self.scan_status.setText("Reading Gmail labels… 0%")
        self.scan_progress.setRange(0, 100)
        self.scan_progress.setValue(0)

        def job() -> dict:
            return self.controller.category_overview(progress=lambda payload: self._worker.progress.emit(payload))

        def finished(result: dict) -> None:
            self._scan_running = False
            self._scan_overview = result
            self.scan_progress.setValue(100)
            self._paint_scan(result)
            self.scan_status.setText(f"Scan is 100% complete. {self.scan_status.text()}")
            self._show_scanned_large_mail()
            if open_dashboard:
                self._show_feature("dashboard")

        def failed(message: str) -> None:
            self._scan_running = False
            self.scan_progress.setValue(0)
            self.scan_status.setText(message)

        self._worker = _Worker(job)
        self._worker.progress.connect(self._show_scan_progress)
        self._worker.ok.connect(finished)
        self._worker.err.connect(failed)
        self._worker.start()

    def _show_scan_progress(self, payload) -> None:
        if not isinstance(payload, dict):
            self.scan_status.setText(str(payload))
            return
        percent = max(0, min(100, int(payload.get("percent") or 0)))
        self.scan_progress.setValue(percent)
        self.scan_status.setText(str(payload.get("text") or f"Scanning… {percent}%"))

    def _run_deeper(self, *, continue_scan: bool) -> None:
        active = self.controller.active_account()
        if not active:
            self.deeper_status.setText("Connect a Gmail account before the deeper scan.")
            return
        if continue_scan:
            self.deeper_status.setText(f"Reading more message ids for {active['email']}…")
        else:
            self.deeper_status.setText(
                f"Measuring the unread and read folders for {active['email']}… "
                "A large mailbox can take a minute. Gmail limits how fast sizes can be read."
            )
        self._deeper_worker = _Worker(lambda: self.controller.deeper_scan(continue_scan=continue_scan))
        self._deeper_worker.ok.connect(lambda result: self._paint_deeper(result, append=continue_scan))
        self._deeper_worker.err.connect(lambda message: self.deeper_status.setText(message))
        self._deeper_worker.start()

    def _paint_deeper_report(self, result: dict) -> None:
        folders = list(result.get("folders") or [])
        if not folders:
            return
        labels = {
            "unread": "Unread",
            "read": "Read",
            "updates": "Updates",
            "promotions": "Promotions",
            "purchases": "Purchases",
            "inbox": "Inbox",
        }
        rows = [
            [
                labels.get(item["state"], item["state"]),
                f"{int(item['count']):,}",
                format_gigabytes(item["bytes"], estimated=bool(item.get("estimated"))),
            ]
            for item in folders
        ]
        total_estimated = any(item.get("estimated") for item in folders if item["state"] in {"unread", "read"})
        rows.append(
            [
                "Unread + read",
                f"{int(result.get('total_count') or 0):,}",
                format_gigabytes(result.get("total_bytes") or 0, estimated=total_estimated),
            ]
        )
        self._fill(self.deeper_report, rows)
        self._deeper_folders = {item["state"]: item for item in folders}

    def _delete_reported_folder(self, state: str) -> None:
        folder = (getattr(self, "_deeper_folders", {}) or {}).get(state)
        if not folder:
            self.deeper_status.setText("Run Deeper scan first so the unread and read sizes are shown.")
            return
        self._state_kind = state
        self._state_folder_selected = state
        self._folder_preview = {
            "state": state,
            "count": folder["count"],
            "bytes": folder["bytes"],
            "estimated": bool(folder.get("estimated")),
        }
        self._confirm_complete_folder(self._folder_preview)

    def _paint_deeper(self, result: dict, *, append: bool) -> None:
        incoming = [
            ["", item.get("subject") or "", format_bytes(item.get("size_bytes") or 0), item["id"]]
            for item in result.get("messages") or []
        ]
        if append and self.deeper_table.rowCount():
            existing = []
            for row in range(self.deeper_table.rowCount()):
                subject = self.deeper_table.item(row, 1)
                size = self.deeper_table.item(row, 2)
                message_id = self.deeper_table.item(row, 3)
                existing.append(["", subject.text() if subject else "", size.text() if size else "", message_id.text() if message_id else ""])
            incoming = existing + incoming
        self._fill(self.deeper_table, incoming, check_column=0)
        if result.get("folders"):
            self._paint_deeper_report(result)
        mailbox = result.get("mailbox_messages")
        total = f"{int(mailbox):,} messages in this mailbox. " if mailbox is not None else ""
        if result.get("folders"):
            unread = next((item for item in result["folders"] if item["state"] == "unread"), None)
            read = next((item for item in result["folders"] if item["state"] == "read"), None)
            unread_text = (
                format_gigabytes(unread["bytes"], estimated=bool(unread.get("estimated"))) if unread else "0.00 GB"
            )
            read_text = format_gigabytes(read["bytes"], estimated=bool(read.get("estimated"))) if read else "0.00 GB"
            total_estimated = any(item.get("estimated") for item in result["folders"] if item["state"] in {"unread", "read"})
            inbox = next((item for item in result["folders"] if item["state"] == "inbox"), None)
            inbox_text = (
                format_gigabytes(inbox["bytes"], estimated=bool(inbox.get("estimated"))) if inbox else "not measured"
            )
            self.deeper_status.setText(
                f"{total}Unread {unread_text}. Read {read_text}. "
                f"Unread + read {format_gigabytes(result.get('total_bytes') or 0, estimated=total_estimated)}. "
                f"Inbox {inbox_text}. Updates, promotions, and purchases are listed with it. "
                "Moving or deleting one of those folders reduces the inbox size. "
                "A tilde means the size is estimated from a sample."
            )
            return
        more = "More ids are available." if result.get("more") else "This is the last page in this pass."
        self.deeper_status.setText(f"{total}Showing {self.deeper_table.rowCount()} message id(s) and sizes. {more}")

    def _clean_deeper(self) -> None:
        ids = self._checked_ids(self.deeper_table, 3)
        if not ids:
            self.deeper_status.setText("Select one or more message ids, then clean them.")
            return
        self._load_cleanup(ids)

    def _chosen_folder(self) -> str:
        if not hasattr(self, "folder_choice"):
            return "unread"
        return str(self.folder_choice.currentData() or "unread")

    def _run_read_state(self, state: str, *, continue_scan: bool) -> None:
        if state not in FOLDER_QUERIES and not str(state).startswith("user:"):
            self.state_status.setText("Choose a folder, then scan it.")
            return
        active = self.controller.active_account()
        if not active:
            self.state_status.setText("Connect a Gmail account before listing unread or read mail.")
            return
        self._state_kind = state
        self._state_folder_selected = ""
        self._folder_preview = None
        self.state_status.setText(f"Reading {state} mail…")
        self._state_worker = _Worker(
            lambda: self.controller.fetch_read_state(state=state, continue_scan=continue_scan)
        )
        self._state_worker.ok.connect(lambda result: self._paint_state(result, append=continue_scan))
        self._state_worker.err.connect(lambda message: self.state_status.setText(message))
        self._state_worker.start()

    def _paint_state(self, result: dict, *, append: bool) -> None:
        incoming = list(result.get("messages") or [])
        if append:
            known = {item["id"] for item in self._state_rows}
            incoming = list(self._state_rows) + [item for item in incoming if item["id"] not in known]
        self._state_rows = incoming
        self._state_kind = str(result.get("state") or self._state_kind)
        self._fill(
            self.state_table,
            [
                ["", item.get("subject") or "(no subject)", item.get("sender") or "", format_bytes(item.get("size_bytes") or 0), item["id"]]
                for item in incoming
            ],
            check_column=0,
        )
        more = " More are available." if result.get("more") else ""
        kept = "This is the Trash folder." if self._state_kind == "trash" else "Starred and important mail are not listed."
        self.state_status.setText(f"Showing {len(incoming)} {self._state_kind} message(s). {kept}{more}")
        if not append:
            self._measure_folder(self._state_kind)

    def _known_folder(self, kind: str) -> dict:
        overview = self._scan_overview if isinstance(getattr(self, "_scan_overview", None), dict) else None
        active = self.controller.active_account()
        if overview is None and active:
            overview = self.controller.last_overview(active["email"]) or {}
        overview = overview or {}
        if kind in {"unread", "read"}:
            stat = (overview.get("filters") or {}).get(kind) or {}
        elif kind == "inbox":
            stat = overview.get("inbox") if isinstance(overview.get("inbox"), dict) else {}
        elif str(kind).startswith("user:"):
            label_id = str(kind).split(":", 1)[1]
            stat = next(
                (item for item in (overview.get("user_folders") or []) if str(item.get("id") or "") == label_id),
                {},
            )
        else:
            stat = (overview.get("categories") or {}).get(kind) or (overview.get("mailboxes") or {}).get(kind) or {}
        if not isinstance(stat, dict):
            stat = {}
        names = FOLDER_TITLES
        return {
            "state": kind,
            "name": str(stat.get("name") or names.get(kind) or kind),
            "count": int(stat.get("count") or 0),
            "bytes": stat.get("bytes"),
            "estimated": bool(stat.get("estimated")),
        }

    def _fill_folder_choice(self, data: dict) -> None:
        if not hasattr(self, "folder_choice"):
            return
        current = self.folder_choice.currentData()
        self.folder_choice.blockSignals(True)
        self.folder_choice.clear()
        for label, key in FOLDER_CHOICES:
            self.folder_choice.addItem(label, key)
        for item in data.get("user_folders") or []:
            self.folder_choice.addItem(str(item.get("name") or "Folder"), f"user:{item.get('id')}")
        index = self.folder_choice.findData(current)
        if index >= 0:
            self.folder_choice.setCurrentIndex(index)
        self.folder_choice.blockSignals(False)

    def _show_folder_progress(self, payload) -> None:
        self.folder_progress.setVisible(True)
        if isinstance(payload, dict):
            self.folder_progress.setValue(max(0, min(100, int(payload.get("percent") or 0))))
            self.state_status.setText(str(payload.get("text") or ""))
            if int(payload.get("percent") or 0) >= 100:
                self._reload_folder_sizes()
            return
        self.state_status.setText(str(payload))

    def _measure_folder(self, kind: str) -> None:
        preview = self._known_folder(kind)
        self._folder_preview = preview
        size = "not measured" if preview["bytes"] is None else format_gigabytes(preview["bytes"], estimated=preview["estimated"])
        self.state_status.setText(
            f"{kind.capitalize()} has {preview['count']:,} message(s), {size}. "
            "Permanently delete, Move folder to Trash, or Move folder to this computer acts on that whole folder."
        )

    def _select_complete_folder(self) -> None:
        if self._state_kind not in FOLDER_QUERIES and not str(self._state_kind).startswith("user:"):
            self.state_status.setText("Scan a folder first.")
            return
        self._set_checks(self.state_table, True)
        kind = self._state_kind or self._chosen_folder()
        checked = len(self._checked_ids(self.state_table, 4))
        self.state_status.setText(
            f"{checked:,} remaining message(s) in {FOLDER_TITLES.get(kind, kind)} are selected. "
            "Delete selected removes them permanently. Move selected to Trash or to this computer moves only those messages."
        )

    def _delete_read_state(self) -> None:
        self._delete_complete_folder(self._chosen_folder())

    def _delete_selected_messages(self) -> None:
        active = self.controller.active_account()
        ids = self._checked_ids(self.state_table, 4)
        rows = {item["id"]: item for item in self._state_rows}
        if not active or not ids:
            self.state_status.setText("Scan a folder, choose Select all, then Permanently delete.")
            return
        try:
            preview = self.controller.permanent_delete_preview(active["email"], ids, require_trash=False)
        except Exception as exc:
            QMessageBox.warning(self, "Delete selected", str(exc))
            return
        kind = self._state_kind or "mail"
        answer = QMessageBox.question(
            self,
            "Delete selected",
            f"Permanently delete {preview['count']} {kind} message(s) ({format_bytes(preview['bytes'])})?\n\n"
            "Yes removes them from Gmail now. They do not go to Trash and cannot be restored.\n"
            "No leaves them where they are.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        email = active["email"]
        try:
            self._ensure_permanent_delete(email)
        except Exception as exc:
            QMessageBox.warning(self, "Delete selected", str(exc))
            return

        def job() -> dict:
            return self.controller.permanent_delete(email, ids, confirmed=True, require_trash=False)

        def finished(result: dict) -> None:
            gone = set(result.get("deleted") or []) | set(result.get("already_gone") or [])
            items = []
            for message_id in ids:
                if message_id not in gone:
                    continue
                row = rows.get(message_id) or {}
                subject = row.get("subject") or "(no subject)"
                sender = row.get("sender") or ""
                content = f"{subject} — {sender}" if sender else subject
                items.append({"content": content, "size_bytes": row.get("size_bytes") or 0})
            if items:
                self.controller.record_removal(email, kind=kind, items=items)
            self._drop_listed_messages(gone)
            removed = sum(int(item["size_bytes"]) for item in items)
            self.state_status.setText(
                f"Deleted {len(gone):,} selected message(s), {format_bytes(removed)}. "
                "They did not go to Trash. The messages still listed can be selected again."
            )

        self.state_status.setText(f"Permanently deleting the selected {kind} mail…")
        self.folder_progress.setVisible(True)
        self.folder_progress.setValue(0)
        self._state_delete_worker = _Worker(job)
        self._state_delete_worker.ok.connect(finished)
        self._state_delete_worker.err.connect(lambda message: QMessageBox.warning(self, "Delete selected", message))
        self._state_delete_worker.start()

    def _selected_message_ids(self) -> tuple[dict | None, list[str]]:
        active = self.controller.active_account()
        ids = self._checked_ids(self.state_table, 4)
        if not active or not ids:
            self.state_status.setText("Scan a folder, tick the messages that remain, then delete or move them.")
            return None, []
        return active, ids

    def _drop_listed_messages(self, gone: set[str]) -> None:
        self._state_rows = [item for item in self._state_rows if item.get("id") not in gone]
        self._fill(
            self.state_table,
            [
                ["", item.get("subject") or "(no subject)", item.get("sender") or "", format_bytes(item.get("size_bytes") or 0), item["id"]]
                for item in self._state_rows
            ],
            check_column=0,
        )

    def _move_selected_to_trash(self) -> None:
        active, ids = self._selected_message_ids()
        if not active:
            return
        answer = QMessageBox.question(
            self,
            "Move selected to Trash",
            f"Move {len(ids):,} selected message(s) to Trash?\n\n"
            "Yes moves only the ticked messages. Gmail can restore Trash for about 30 days.\n"
            "No leaves them where they are.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._move_selected(active["email"], ids, "trash")

    def _move_selected_to_computer(self) -> None:
        active, ids = self._selected_message_ids()
        if not active:
            return
        answer = QMessageBox.question(
            self,
            "Move selected to this computer",
            f"Save {len(ids):,} selected message(s) on this computer and remove them from Gmail?\n\n"
            "Yes keeps a file you can restore from Local archive. The Gmail copy is erased and does not go to Trash.\n"
            "No leaves them where they are.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        email = active["email"]
        try:
            self._ensure_permanent_delete(email)
        except Exception as exc:
            QMessageBox.warning(self, "Move to this computer", str(exc))
            return
        self._move_selected(email, ids, "local")

    def _move_selected(self, email: str, ids: list[str], destination: str) -> None:
        def job(report) -> dict:
            return self.controller.move_selected_messages(
                email, ids, confirmed=True, destination=destination, progress=report
            )

        def finished(result: dict) -> None:
            moved = set(result.get("moved") or [])
            self._drop_listed_messages(moved)
            self.folder_progress.setValue(100)
            if destination == "trash":
                self.state_status.setText(
                    f"Moved {len(moved):,} selected message(s) to Trash. They can be restored for about 30 days."
                )
            else:
                self.state_status.setText(
                    f"Saved {len(moved):,} selected message(s) on this computer and removed them from Gmail."
                )

        label = "Trash" if destination == "trash" else "this computer"
        self._start_folder_job(f"Moving the selected messages to {label}… 0%", job, finished)

    def _move_complete_folder(self) -> None:
        kind = self._chosen_folder()
        if kind == "trash":
            self.state_status.setText("Trash is already the Trash folder.")
            return
        active = self.controller.active_account()
        if not active:
            self.state_status.setText("Connect a Gmail account before moving a folder.")
            return
        self._confirm_move_folder(self._known_folder(kind))

    def _confirm_move_folder(self, preview: dict) -> None:
        kind = str(preview.get("state") or self._state_kind)
        title = str(preview.get("name") or kind)
        count = int(preview.get("count") or 0)
        if count == 0 and preview.get("bytes") == 0:
            self.state_status.setText(f"The {title} folder is already empty.")
            return
        answer = QMessageBox.question(
            self,
            "Move to Trash",
            f"Move the messages in {title} to Trash?\n\n"
            f"{count:,} message(s), {format_gigabytes(preview.get('bytes') or 0, estimated=bool(preview.get('estimated')))}.\n\n"
            "Yes moves that folder out of the inbox. Gmail can restore Trash for about 30 days. "
            "Starred and important mail stay. The inbox size on the dashboard drops by this folder.\n"
            "No leaves the folder where it is.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        active = self.controller.active_account()
        if not active:
            return

        def job(report) -> dict:
            return self.controller.move_folder_to_trash(active["email"], state=kind, confirmed=True, progress=report)

        def finished(result: dict) -> None:
            if not result.get("complete"):
                self.state_status.setText(result.get("stopped") or "This folder is not finished. Run it again to continue.")
                return
            self._state_rows = []
            self._state_folder_selected = ""
            self._folder_preview = None
            self._fill(self.state_table, [])
            inbox = result.get("inbox_bytes")
            inbox_text = "not measured" if inbox is None else format_gigabytes(inbox, estimated=bool(result.get("inbox_estimated")))
            self._show_feature("dashboard")
            if hasattr(self, "removed_status"):
                self.removed_status.setText(
                    f"Moved the {kind} folder to Trash. Inbox is now {inbox_text}. "
                    "Nothing was permanently deleted. Restore it from Trash within about 30 days if you still need it."
                )

        self._start_folder_job(f"Moving the messages in {title} to Trash… 0%", job, finished)

    def _move_folder_local(self) -> None:
        kind = self._chosen_folder()
        active = self.controller.active_account()
        if not active:
            self.state_status.setText("Connect a Gmail account before moving a folder.")
            return
        preview = self._known_folder(kind)
        count = int(preview.get("count") or 0)
        if count == 0 and preview.get("bytes") == 0:
            self.state_status.setText(f"The {kind} folder is already empty.")
            return
        size = "not measured" if preview.get("bytes") is None else format_gigabytes(preview.get("bytes") or 0, estimated=bool(preview.get("estimated")))
        answer = QMessageBox.question(
            self,
            "Move to this computer",
            f"Move the complete {kind} folder onto this computer?\n\n"
            f"{count:,} message(s), {size}.\n\n"
            "Yes saves each message on this computer, then removes it from Gmail. "
            "Open Restore and choose a folder to copy a saved message back out as a file. "
            "That does not put the original message back into Gmail.\n"
            "No leaves the folder in Gmail.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        email = active["email"]
        try:
            self._ensure_permanent_delete(email)
        except Exception as exc:
            QMessageBox.warning(self, "Move to this computer", str(exc))
            return

        def job(report) -> dict:
            return self.controller.move_folder_to_local(email, state=kind, confirmed=True, progress=report)

        def finished(result: dict) -> None:
            if not result.get("complete"):
                self.state_status.setText(result.get("stopped") or "This folder is not finished. Run it again to continue.")
                return
            self._show_feature("restore")
            if hasattr(self, "local_status"):
                self.local_status.setText(
                    f"Saved the {kind} folder on this computer and removed it from Gmail. "
                    "Choose a file below, then Restore selected file."
                )

        self._start_folder_job(f"Saving the {kind} folder on this computer, then removing it from Gmail…", job, finished)

    def _start_folder_job(self, status: str, call, finished) -> None:
        self.folder_progress.setVisible(True)
        self.folder_progress.setValue(0)
        self.state_status.setText(status)

        def job() -> dict:
            return call(lambda text: self._folder_worker.progress.emit(text))

        self._folder_worker = _Worker(job)
        self._folder_worker.progress.connect(self._show_folder_progress)
        self._folder_worker.ok.connect(finished)
        self._folder_worker.err.connect(lambda message: self.state_status.setText(message))
        self._folder_worker.start()

    def _delete_complete_folder(self, kind: str) -> None:
        active = self.controller.active_account()
        if not active:
            self.state_status.setText("Connect a Gmail account before deleting a folder.")
            return
        self._confirm_complete_folder(self._known_folder(kind))

    def _confirm_complete_folder(self, preview: dict) -> None:
        kind = str(preview.get("state") or self._state_kind)
        title = str(preview.get("name") or kind)
        count = int(preview.get("count") or 0)
        if count == 0 and preview.get("bytes") == 0:
            self.state_status.setText(f"The {title} folder is already empty.")
            return
        answer = QMessageBox.question(
            self,
            "Erase folder contents",
            f"Erase the messages in {title}?\n\n"
            f"{count:,} message(s), {format_gigabytes(preview.get('bytes') or 0, estimated=bool(preview.get('estimated')))}.\n\n"
            "Yes erases the messages. The folder stays, and its size becomes 0 when this reaches 100%. "
            "The messages do not go to Trash and cannot be restored.\n"
            "No leaves the messages where they are.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        active = self.controller.active_account()
        if not active:
            return
        email = active["email"]
        try:
            self._ensure_permanent_delete(email)
        except Exception as exc:
            QMessageBox.warning(self, "Permanently delete", str(exc))
            return

        def job(report) -> dict:
            return self.controller.clear_folder(email, state=kind, confirmed=True, progress=report)

        def finished(result: dict) -> None:
            if not result.get("complete"):
                self.state_status.setText(result.get("stopped") or "This folder is not finished. Run it again to continue.")
                return
            self.folder_progress.setVisible(True)
            self.folder_progress.setValue(100)
            active = self.controller.active_account()
            saved = self.controller.last_overview(active["email"]) if active else None
            if isinstance(saved, dict):
                self._scan_overview = saved
                self._paint_scan(saved)
            self._state_rows = []
            self._fill(self.state_table, [])
            self.state_status.setText(f"{title} is 100% complete. The folder is still there and its size is 0.")

        self._start_folder_job(f"Erasing {title}… 0%", job, finished)

    def _erase_listed_folders(self) -> None:
        active = self.controller.active_account()
        if not active:
            self.state_status.setText("Connect a Gmail account before erasing folders.")
            return
        answer = QMessageBox.question(
            self,
            "Erase folder contents",
            "Erase the messages in Inbox, Drafts, Sent, Trash, Important, Spam, Starred, Scheduled, All Mail, "
            "the scanned folders, and folders you created?\n\n"
            "Yes erases the messages. Each folder stays, and its size becomes 0 when that folder reaches 100%. "
            "The messages do not go to Trash and cannot be restored.\n"
            "No leaves the messages where they are.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        email = active["email"]
        try:
            self._ensure_permanent_delete(email)
        except Exception as exc:
            QMessageBox.warning(self, "Permanently delete", str(exc))
            return

        def job(report) -> dict:
            return self.controller.clear_requested_folders(email, confirmed=True, progress=report)

        def finished(result: dict) -> None:
            self._reload_folder_sizes()
            self.folder_progress.setVisible(True)
            if not result.get("complete"):
                self.state_status.setText(result.get("stopped") or "This erase stopped. Run Erase listed folders again to continue.")
                return
            self.folder_progress.setValue(100)
            self.state_status.setText(
                "100% complete. Inbox, Drafts, Sent, Trash, Important, Spam, Starred, Scheduled, All Mail, "
                "the scanned folders, and your folders are still there, and their size is 0."
            )

        self._start_folder_job("Erasing folder contents… 0%", job, finished)

    def _show_removal(self, email: str, kind: str, ids: list[str], rows: dict, result: dict, *, content_key: str) -> None:
        gone = set(result.get("deleted") or []) | set(result.get("already_gone") or [])
        items = []
        for message_id in ids:
            if message_id not in gone:
                continue
            row = rows.get(message_id) or {}
            if content_key == "filename":
                content = row.get("content") or row.get("filename") or "(no name)"
                size = row.get("size_bytes") or 0
                items.append({"content": content, "size_bytes": size})
            else:
                subject = row.get("subject") or "(no subject)"
                sender = row.get("sender") or ""
                content = f"{subject} — {sender}" if sender else subject
                items.append({"content": content, "size_bytes": row.get("size_bytes") or 0})
        if items:
            self.controller.record_removal(email, kind=kind, items=items)
        self._show_feature("dashboard")

    def _page_large(self) -> QWidget:
        page, layout = self._feature("Large emails")
        layout.addWidget(self._muted(
            "1. Select the large emails, or choose Select all.\n"
            "2. Move selected to Trash. Then open Cleanup, choose Trash, and choose Permanently delete selected. "
            "Until that second step, Gmail can still restore Trash for about 30 days.\n"
            "3. Or choose Delete selected without Trash. That asks Yes or No. "
            "Yes removes the selected large emails and their attachments immediately. "
            "They do not go to Trash and cannot be restored."
        ))
        self.large_status = QLabel("Large emails have not been loaded.")
        self.large_status.setWordWrap(True)
        self._large_rows = None
        self._large_running = False
        layout.addWidget(self.large_status)
        self.large_table = self._table(["", "Sender", "Subject", "Date", "Size", "Id"])
        layout.addWidget(self.large_table)
        row = QHBoxLayout()
        select = QPushButton("Select all")
        select.setObjectName("secondary")
        select.clicked.connect(lambda: self._set_checks(self.large_table, True))
        clear = QPushButton("Clear")
        clear.setObjectName("secondary")
        clear.clicked.connect(lambda: self._set_checks(self.large_table, False))
        exclude = QPushButton("Exclude selected")
        exclude.setObjectName("secondary")
        exclude.clicked.connect(self._exclude_large)
        for button in (select, clear, exclude):
            row.addWidget(button)
        layout.addLayout(row)
        actions = QHBoxLayout()
        trash = QPushButton("Move selected to Trash")
        trash.setObjectName("primary")
        trash.clicked.connect(self._move_large_to_trash)
        wipe = QPushButton("Delete selected without Trash")
        wipe.setObjectName("secondary")
        wipe.clicked.connect(self._delete_large_without_trash)
        actions.addWidget(trash)
        actions.addWidget(wipe)
        layout.addLayout(actions)
        return page

    def _show_scanned_large_mail(self) -> None:
        large = self.controller.peek_large_messages()
        if large is not None and hasattr(self, "large_table"):
            self._large_rows = large
            self._large_running = False
            self._paint_large(large)
        attachments = self.controller.peek_attachment_candidates()
        if attachments is not None and hasattr(self, "attach_table"):
            self._attachment_payload = attachments
            self._attachment_running = False
            self._paint_attachments(attachments)

    def _refresh_large(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        if self._large_rows is not None:
            self._paint_large(self._large_rows)
            return
        if self._large_running:
            return
        self._large_running = True
        minimum = format_bytes(self.controller.settings.large_message_bytes)
        self.large_status.setText(f"Looking up emails larger than {minimum}…")
        email = active["email"]

        def finished(rows: list) -> None:
            self._large_running = False
            self._large_rows = rows
            self._paint_large(rows)

        def failed(message: str) -> None:
            self._large_running = False
            self.large_status.setText(message)

        self._large_worker = _Worker(lambda: self.controller.fetch_large_messages(email))
        self._large_worker.ok.connect(finished)
        self._large_worker.err.connect(failed)
        self._large_worker.start()

    def _paint_large(self, rows: list[dict]) -> None:
        minimum = format_bytes(self.controller.large_message_floor())
        if rows:
            self.large_status.setText(f"{len(rows)} email(s) larger than {minimum}.")
        else:
            self.large_status.setText(f"No emails larger than {minimum} were found outside Trash.")
        painted = [["", item["sender"], item["subject"], item.get("date") or "", format_bytes(item["size_bytes"]), item["id"]] for item in rows]
        self._fill(self.large_table, painted, check_column=0)

    def _exclude_large(self) -> None:
        active = self.controller.active_account()
        ids = self._checked_ids(self.large_table, 5)
        if active and ids:
            self.controller.exclude_messages(active["email"], ids)
            self._large_rows = None
            self._refresh_large()

    def _selected_large_ids(self) -> tuple[dict | None, list[str]]:
        active = self.controller.active_account()
        ids = self._checked_ids(self.large_table, 5)
        if not active or not ids:
            self.large_status.setText("Select one or more large emails first. Select all checks every row.")
            return None, []
        return active, ids

    def _move_large_to_trash(self) -> None:
        active, ids = self._selected_large_ids()
        if not active:
            return
        try:
            preview = self.controller.cleanup_preview(active["email"], ids)
        except Exception as exc:
            QMessageBox.warning(self, "Move to Trash", str(exc))
            return
        answer = QMessageBox.question(
            self,
            "Move large emails to Trash",
            f"Move {preview['count']} large email(s) ({format_bytes(preview['bytes'])}) to Gmail Trash?\n\n"
            "This does not permanently delete them. Next, open Cleanup, choose Trash, and choose Permanently delete selected.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = self.controller.cleanup(active["email"], ids, confirmed=True)
        except Exception as exc:
            QMessageBox.warning(self, "Move to Trash", str(exc))
            return
        QMessageBox.information(
            self,
            "Move to Trash",
            f"Moved {len(result['trashed'])} large email(s) to Trash. "
            "Open Cleanup, choose Trash, then choose Permanently delete selected.",
        )
        self._large_rows = None
        self._refresh_large()

    def _delete_large_without_trash(self) -> None:
        active, ids = self._selected_large_ids()
        if not active:
            return
        try:
            preview = self.controller.permanent_delete_preview(active["email"], ids, require_trash=False)
        except Exception as exc:
            QMessageBox.warning(self, "Delete without Trash", str(exc))
            return
        answer = QMessageBox.question(
            self,
            "Delete without Trash",
            f"Permanently delete {preview['count']} large email(s) ({format_bytes(preview['bytes'])}) and their attachments?\n\n"
            "Yes removes them from Gmail now. They do not go to Trash and cannot be restored.\n"
            "No leaves them where they are.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        email = active["email"]
        try:
            self._ensure_permanent_delete(email)
        except Exception as exc:
            QMessageBox.warning(self, "Delete without Trash", str(exc))
            return

        def job() -> dict:
            return self.controller.permanent_delete(email, ids, confirmed=True, require_trash=False)

        def finished(result: dict) -> None:
            deleted = result.get("deleted") or []
            gone = result.get("already_gone") or []
            lines = []
            if deleted:
                lines.append(
                    f"Permanently deleted {len(deleted)} large email(s) and their attachments. "
                    "They are not in Trash and cannot be restored."
                )
            if gone:
                lines.append(f"{len(gone)} were already gone from Gmail.")
            if not lines:
                lines.append("No large emails were permanently deleted.")
            QMessageBox.information(self, "Delete without Trash", " ".join(lines))
            self._reload_large()

        self.large_status.setText("Permanently deleting the selected large emails…")
        self._large_delete_worker = _Worker(job)
        self._large_delete_worker.ok.connect(finished)
        self._large_delete_worker.err.connect(lambda message: QMessageBox.warning(self, "Delete without Trash", message))
        self._large_delete_worker.start()

    def _ensure_permanent_delete(self, email: str) -> None:
        account = next((item for item in self.controller.list_accounts() if item.get("email") == email), {})
        if not has_permanent_delete(account.get("scopes")):
            self.controller.connect_google(email, purpose="permanent_delete")

    def _reload_large(self) -> None:
        active = self.controller.active_account()
        if not active or self._large_running:
            return
        self._large_running = True
        self._large_rows = None
        email = active["email"]
        minimum = format_bytes(self.controller.settings.large_message_bytes)
        self.large_status.setText(f"Checking Gmail for emails larger than {minimum}…")

        def finished(rows: list) -> None:
            self._large_running = False
            self._large_rows = rows
            self._paint_large(rows)

        def failed(message: str) -> None:
            self._large_running = False
            self.large_status.setText(message)

        self._large_worker = _Worker(lambda: self.controller.fetch_large_messages(email, live=True))
        self._large_worker.ok.connect(finished)
        self._large_worker.err.connect(failed)
        self._large_worker.start()

    def _page_attachments(self) -> QWidget:
        page, layout = self._feature("Large attachments")
        layout.addWidget(self._muted(
            "Select all, or tick the attachments you want, then choose Delete selected. "
            "Yes removes those emails and their attachments immediately. "
            "They do not go to Trash and cannot be restored. "
            "The dashboard then shows the file name and size that was removed."
        ))
        self.attach_banner = QLabel("")
        self.attach_banner.setWordWrap(True)
        self._attachment_payload = None
        self._attachment_running = False
        layout.addWidget(self.attach_banner)
        self.attach_table = self._table(["", "File", "Size", "Sender", "Subject", "Date", "Id"])
        layout.addWidget(self.attach_table)
        actions = QHBoxLayout()
        select = QPushButton("Select all")
        select.setObjectName("secondary")
        select.clicked.connect(lambda: self._set_checks(self.attach_table, True))
        clear = QPushButton("Clear")
        clear.setObjectName("secondary")
        clear.clicked.connect(lambda: self._set_checks(self.attach_table, False))
        wipe = QPushButton("Delete selected")
        wipe.setObjectName("primary")
        wipe.clicked.connect(self._delete_attachments_without_trash)
        button = QPushButton("Archive selected locally")
        button.setObjectName("secondary")
        button.clicked.connect(self._archive_selected_local)
        for action in (select, clear, wipe, button):
            actions.addWidget(action)
        layout.addLayout(actions)
        return page

    def _refresh_attachments(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        if self._attachment_payload is not None:
            self._paint_attachments(self._attachment_payload)
            return
        if self._attachment_running:
            return
        self._attachment_running = True
        minimum = format_bytes(self.controller.settings.large_attachment_bytes)
        self.attach_banner.setText(f"Looking up attachments larger than {minimum}…")
        email = active["email"]

        def finished(payload: dict) -> None:
            self._attachment_running = False
            self._attachment_payload = payload
            self._paint_attachments(payload)

        def failed(message: str) -> None:
            self._attachment_running = False
            self.attach_banner.setText(message)

        self._attachment_worker = _Worker(lambda: self.controller.fetch_attachment_candidates(email))
        self._attachment_worker.ok.connect(finished)
        self._attachment_worker.err.connect(failed)
        self._attachment_worker.start()

    def _paint_attachments(self, payload: dict) -> None:
        minimum = format_bytes(payload.get("minimum_bytes") or self.controller.attachment_floor())
        rows = []
        for item in payload["attachments"]:
            rows.append(["", item["filename"], format_bytes(item["size_bytes"]), item["sender"], item["subject"], item.get("date") or "", item["message_id"]])
        if rows:
            self.attach_banner.setText(
                f"{len(rows)} attachment(s) larger than {minimum}. Estimated size {format_bytes(payload['estimated_bytes'])}."
            )
        else:
            self.attach_banner.setText(f"No matching attachments larger than {minimum} were found outside Trash.")
        self._fill(self.attach_table, rows, check_column=0)
        self._attachment_rows = payload["attachments"]

    def _archive_selected_local(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        selected = []
        for row, item in enumerate(getattr(self, "_attachment_rows", [])):
            box = self.attach_table.cellWidget(row, 0)
            if isinstance(box, QCheckBox) and box.isChecked():
                selected.append(item)
        if not selected:
            return
        answer = QMessageBox.question(
            self,
            "Local archive",
            f"Save {len(selected)} attachment(s) on this device? Gmail messages will stay where they are.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.controller.archive_local(active["email"], selected, confirmed=True)
        except Exception as exc:
            QMessageBox.warning(self, "Archive", str(exc))
            return
        QMessageBox.information(self, "Archive", "The local archive was verified. The Gmail messages were not moved.")

    def _delete_attachments_without_trash(self) -> None:
        active = self.controller.active_account()
        ids = list(dict.fromkeys(self._checked_ids(self.attach_table, 6)))
        if not active or not ids:
            self.attach_banner.setText("Select one or more large attachments first.")
            return
        try:
            preview = self.controller.permanent_delete_preview(active["email"], ids, require_trash=False)
        except Exception as exc:
            QMessageBox.warning(self, "Delete without Trash", str(exc))
            return
        chosen_items = []
        for row, item in enumerate(getattr(self, "_attachment_rows", [])):
            box = self.attach_table.cellWidget(row, 0)
            if isinstance(box, QCheckBox) and box.isChecked():
                chosen_items.append(
                    {
                        "id": str(item.get("message_id") or ""),
                        "content": item.get("filename") or item.get("subject") or "(no name)",
                        "size_bytes": int(item.get("size_bytes") or 0),
                    }
                )
        answer = QMessageBox.question(
            self,
            "Delete selected",
            f"Permanently delete {preview['count']} email(s) ({format_bytes(preview['bytes'])}) and their attachments?\n\n"
            "Yes removes them from Gmail now. They do not go to Trash and cannot be restored.\n"
            "No leaves them where they are.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        email = active["email"]
        try:
            self._ensure_permanent_delete(email)
        except Exception as exc:
            QMessageBox.warning(self, "Delete without Trash", str(exc))
            return

        def job() -> dict:
            return self.controller.permanent_delete(email, ids, confirmed=True, require_trash=False)

        def finished(result: dict) -> None:
            gone = set(result.get("deleted") or []) | set(result.get("already_gone") or [])
            items = [item for item in chosen_items if item["id"] in gone]
            if items:
                self.controller.record_removal(email, kind="attachments", items=items)
            self._attachment_payload = None
            self._show_feature("dashboard")

        self.attach_banner.setText("Permanently deleting the selected emails and attachments…")
        self._attach_delete_worker = _Worker(job)
        self._attach_delete_worker.ok.connect(finished)
        self._attach_delete_worker.err.connect(lambda message: QMessageBox.warning(self, "Delete without Trash", message))
        self._attach_delete_worker.start()

    def _reload_attachments(self) -> None:
        active = self.controller.active_account()
        if not active or self._attachment_running:
            return
        self._attachment_running = True
        self._attachment_payload = None
        email = active["email"]

        def finished(payload: dict) -> None:
            self._attachment_running = False
            self._attachment_payload = payload
            self._paint_attachments(payload)

        def failed(message: str) -> None:
            self._attachment_running = False
            self.attach_banner.setText(message)

        self._attachment_worker = _Worker(lambda: self.controller.fetch_attachment_candidates(email, live=True))
        self._attachment_worker.ok.connect(finished)
        self._attachment_worker.err.connect(failed)
        self._attachment_worker.start()

    def _page_cleanup(self) -> QWidget:
        page, layout = self._feature("Cleanup confirmation")
        layout.addWidget(
            self._muted(
                "Move selected mail to Gmail Trash. Trash can be restored for about 30 days. "
                "Permanently delete is a separate step, and only for mail already in Trash. That step asks Yes or No."
            )
        )
        self.cleanup_summary = QLabel("Loading a cleanup preview…")
        self._cleanup_category = None
        self.cleanup_summary.setWordWrap(True)
        self._cleanup_running = False
        layout.addWidget(self.cleanup_summary)
        self.cleanup_table = self._table(["", "Sender", "Subject", "Date", "Size", "Id"])
        layout.addWidget(self.cleanup_table, stretch=1)
        row = QHBoxLayout()
        for category in ("suggested", "trash", "spam", "promotions", "social", "forums"):
            button = QPushButton(category.title())
            button.setObjectName("secondary")
            button.clicked.connect(lambda _checked=False, name=category: self._load_category(None if name == "suggested" else name))
            row.addWidget(button)
        layout.addLayout(row)
        actions = QHBoxLayout()
        trash = QPushButton("Move selected to Trash")
        trash.setObjectName("primary")
        trash.clicked.connect(self._confirm_trash)
        actions.addWidget(trash)
        wipe = QPushButton("Permanently delete selected")
        wipe.setObjectName("secondary")
        wipe.clicked.connect(self._confirm_permanent_delete)
        actions.addWidget(wipe)
        actions.addStretch(1)
        layout.addLayout(actions)
        return page

    def _refresh_cleanup(self) -> None:
        self._load_category(None)

    def _load_category(self, category: str | None) -> None:
        active = self.controller.active_account()
        if not active:
            return
        if self._cleanup_running:
            return
        self._cleanup_running = True
        self._cleanup_category = category
        label = category or "suggested"
        self.cleanup_summary.setText(f"Loading {label} mail…")
        email = active["email"]

        def finished(messages: list) -> None:
            self._cleanup_running = False
            self._show_cleanup_rows(messages)
            if not messages:
                if category == "trash":
                    self.cleanup_summary.setText("No messages were found in Trash.")
                else:
                    self.cleanup_summary.setText(f"No {label} messages were found for cleanup.")

        def failed(message: str) -> None:
            self._cleanup_running = False
            self.cleanup_summary.setText(message)

        self._cleanup_worker = _Worker(lambda: self.controller.fetch_cleanup_messages(email, category))
        self._cleanup_worker.ok.connect(finished)
        self._cleanup_worker.err.connect(failed)
        self._cleanup_worker.start()

    def _load_cleanup(self, message_ids: list[str]) -> None:
        active = self.controller.active_account()
        if not active:
            return
        indexed = self.controller.indexed_messages(active["email"])
        messages = [indexed[item] for item in message_ids if item in indexed]
        self._cleanup_category = None
        self._show_cleanup_rows(messages)
        self._show_feature("cleanup")

    def _show_cleanup_rows(self, messages: list[dict]) -> None:
        rows = [["", item["sender"], item["subject"], item.get("date") or "", format_bytes(item["size_bytes"]), item["id"]] for item in messages]
        self._fill(self.cleanup_table, rows, check_column=0)
        self._set_checks(self.cleanup_table, True)
        total = sum(int(item["size_bytes"]) for item in messages)
        if self._cleanup_category == "trash":
            self.cleanup_summary.setText(
                f"{len(messages)} message(s) in Trash, {format_bytes(total)}. "
                "Permanently delete asks Yes or No. Yes removes the selected mail forever. No leaves it in Trash."
            )
        else:
            self.cleanup_summary.setText(
                f"{len(messages)} message(s), {format_bytes(total)}. "
                "Starred and important mail is not preselected by the savings figure, but anything you check here will be included."
            )

    def _confirm_trash(self) -> None:
        active = self.controller.active_account()
        ids = self._checked_ids(self.cleanup_table, 5)
        if not active or not ids:
            return
        try:
            preview = self.controller.cleanup_preview(active["email"], ids)
        except Exception as exc:
            QMessageBox.warning(self, "Cleanup", str(exc))
            return
        answer = QMessageBox.question(
            self,
            "Move to Trash",
            f"Move {preview['count']} message(s) ({format_bytes(preview['bytes'])}) to Gmail Trash?\n\n"
            "This does not permanently delete them. Choose Yes only if this summary is correct.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = self.controller.cleanup(active["email"], ids, confirmed=True)
        except Exception as exc:
            QMessageBox.warning(self, "Cleanup", str(exc))
            return
        QMessageBox.information(self, "Cleanup", f"Moved {len(result['trashed'])} message(s) to Trash. Nothing was permanently deleted.")

    def _confirm_permanent_delete(self) -> None:
        active = self.controller.active_account()
        ids = self._checked_ids(self.cleanup_table, 5)
        if not active or not ids:
            return
        if self._cleanup_category != "trash":
            QMessageBox.information(
                self,
                "Permanent delete",
                "Open Trash first. Only mail already in Trash can be permanently deleted.",
            )
            return
        try:
            preview = self.controller.permanent_delete_preview(active["email"], ids)
        except Exception as exc:
            QMessageBox.warning(self, "Permanent delete", str(exc))
            return
        answer = QMessageBox.question(
            self,
            "Permanent delete",
            f"Permanently delete {preview['count']} message(s) ({format_bytes(preview['bytes'])}) from Trash?\n\n"
            "Yes removes them forever. Gmail will not keep them for 30 days, and this app cannot restore them.\n"
            "No leaves them in Trash.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._run_permanent_delete(active["email"], ids)

    def _run_permanent_delete(self, email: str, ids: list[str]) -> None:
        def job() -> dict:
            try:
                return self.controller.permanent_delete(email, ids, confirmed=True)
            except NeedsReconnect:
                self.controller.connect_google(email, purpose="permanent_delete")
                return self.controller.permanent_delete(email, ids, confirmed=True)

        def finished(result: dict) -> None:
            deleted = result.get("deleted") or []
            gone = result.get("already_gone") or []
            lines = []
            if deleted:
                lines.append(f"Permanently deleted {len(deleted)} message(s). They are gone from Trash.")
            if gone:
                lines.append(f"{len(gone)} message(s) were already gone from Gmail.")
            if not lines:
                lines.append("No messages were permanently deleted.")
            QMessageBox.information(self, "Permanent delete", " ".join(lines))
            self._load_category("trash")

        self.cleanup_summary.setText("Permanently deleting the selected Trash messages…")
        self._delete_worker = _Worker(job)
        self._delete_worker.ok.connect(finished)
        self._delete_worker.err.connect(lambda message: QMessageBox.warning(self, "Permanent delete", message))
        self._delete_worker.start()

    def _page_local(self) -> QWidget:
        page, layout = self._feature("Local archive")
        self.local_status = QLabel("Local archives saved on this computer.")
        self.local_status.setWordWrap(True)
        layout.addWidget(self.local_status)
        save = QPushButton("Save largest attachment on this computer")
        save.setObjectName("primary")
        save.clicked.connect(self._save_largest_local)
        layout.addWidget(save, alignment=Qt.AlignmentFlag.AlignLeft)
        self.local_table = self._table(["File", "Size", "Verified", "Restored", "Id"])
        layout.addWidget(self.local_table, stretch=1)
        return page

    def _refresh_local(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        rows = [
            [item["original_filename"], format_bytes(item["stored_size"]), str(item["verified"]), str(item["restored"]), item["id"]]
            for item in self.controller.list_local_archives(active["email"])
        ]
        if rows:
            self.local_status.setText(f"{len(rows)} file(s) saved on this computer. Gmail was not changed.")
        else:
            self.local_status.setText("No files are saved on this computer yet. Save the largest attachment to review one here.")
        self._fill(self.local_table, rows)

    def _save_largest_local(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        self.local_status.setText("Saving the largest attachment on this computer…")
        email = active["email"]

        def job() -> dict:
            payload = self.controller.fetch_attachment_candidates(email)
            items = payload.get("attachments") or []
            if not items:
                return {"entries": []}
            return self.controller.archive_local(email, [items[0]], confirmed=True)

        def finished(result: dict) -> None:
            count = len(result.get("entries") or [])
            self.local_status.setText(
                f"Saved {count} file(s) on this computer. Gmail was not changed."
                if count
                else "No attachment large enough to save was found."
            )
            self._refresh_local()

        self._local_worker = _Worker(job)
        self._local_worker.ok.connect(finished)
        self._local_worker.err.connect(lambda message: self.local_status.setText(message))
        self._local_worker.start()

    def _page_cloud(self) -> QWidget:
        page, layout = self._feature("Cloud archive")
        self.cloud_text = QLabel("Cloud storage is optional and stays separate from Google One.")
        self.cloud_text.setWordWrap(True)
        layout.addWidget(self.cloud_text)
        self.cloud_consent = QCheckBox("I agree to the displayed price, billing period, capacity, and renewal.")
        layout.addWidget(self.cloud_consent)
        self.cloud_pay = QPushButton("Continue to payment")
        self.cloud_pay.setObjectName("primary")
        self.cloud_pay.clicked.connect(self._checkout)
        layout.addWidget(self.cloud_pay, alignment=Qt.AlignmentFlag.AlignLeft)
        copy = QPushButton("Copy local archives into the demo trial")
        copy.setObjectName("secondary")
        copy.clicked.connect(self._copy_local_to_cloud)
        layout.addWidget(copy, alignment=Qt.AlignmentFlag.AlignLeft)
        self.cloud_table = self._table(["File", "Size", "Verified", "Id"])
        layout.addWidget(self.cloud_table, stretch=1)
        return page

    def _refresh_cloud(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        try:
            quote = self.controller.cloud_quote(active["email"])
            self._quote = quote
            trial = quote.get("billing_period") == "trial"
            self.cloud_text.setText(
                f"{quote['plan_name']}: {quote['total']} {quote['currency']} for {quote['storage_gb']} GB. "
                f"{quote.get('consent_text', '')}"
            )
            self.cloud_consent.setVisible(not trial)
            self.cloud_pay.setVisible(not trial)
        except Exception as exc:
            self._quote = None
            self.cloud_text.setText(str(exc))
            self.cloud_consent.setVisible(False)
            self.cloud_pay.setVisible(False)
        objects = self.controller.cloud_archives(active["email"])
        self._fill(
            self.cloud_table,
            [[item.get("filename") or "", format_bytes(item.get("size_bytes")), str(item.get("verified")), item.get("id") or ""] for item in objects],
        )

    def _copy_local_to_cloud(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        self.cloud_text.setText("Copying local archives into the demo trial…")
        email = active["email"]

        def finished(result: dict) -> None:
            count = len(result.get("objects") or [])
            self.cloud_text.setText(f"Copied {count} file(s) into the demo trial. No card was charged.")
            self._refresh_cloud()

        self._cloud_worker = _Worker(lambda: self.controller.copy_local_archives_to_cloud(email, confirmed=True))
        self._cloud_worker.ok.connect(finished)
        self._cloud_worker.err.connect(lambda message: self.cloud_text.setText(message))
        self._cloud_worker.start()

    def _checkout(self) -> None:
        active = self.controller.active_account()
        if not active or not getattr(self, "_quote", None):
            return
        if not self.cloud_consent.isChecked():
            QMessageBox.warning(self, "Payment", "Tick the consent box to continue. You have not been charged.")
            return
        try:
            result = self.controller.cloud_checkout(active["email"], self._quote["quote_id"], consent=True)
        except Exception as exc:
            QMessageBox.warning(self, "Payment", str(exc))
            return
        QMessageBox.information(self, "Payment", str(result))

    def _page_restore(self) -> QWidget:
        page, layout = self._feature("Restore center")
        note = QLabel(self.controller.restore_limitation())
        note.setWordWrap(True)
        layout.addWidget(note)
        self.restore_table = self._table(["File", "Checksum", "Id"])
        layout.addWidget(self.restore_table)
        button = QPushButton("Restore selected file")
        button.setObjectName("primary")
        button.clicked.connect(self._restore_selected)
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        return page

    def _refresh_restore(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        rows = [[item["original_filename"], item["sha256"], item["id"]] for item in self.controller.list_local_archives(active["email"])]
        self._fill(self.restore_table, rows)

    def _restore_selected(self) -> None:
        active = self.controller.active_account()
        row = self.restore_table.currentRow()
        if not active or row < 0:
            return
        archive_id = self.restore_table.item(row, 2).text()
        dest = QFileDialog.getExistingDirectory(self, "Choose a restore folder")
        if not dest:
            return
        try:
            result = self.controller.restore_local(active["email"], archive_id, Path(dest))
        except Exception as exc:
            QMessageBox.warning(self, "Restore", str(exc))
            return
        QMessageBox.information(self, "Restore", f"Restored to {result['path']}\n\n{result['limitation']}")

    def _page_storage(self) -> QWidget:
        page, layout = self._feature("Google account storage")
        self.storage_text = QLabel("")
        self.storage_text.setWordWrap(True)
        layout.addWidget(self.storage_text)
        link = QPushButton("Google One plans")
        link.setObjectName("secondary")
        link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GOOGLE_ONE_PLANS_URL)))
        layout.addWidget(link, alignment=Qt.AlignmentFlag.AlignLeft)
        allow = QPushButton("Allow Google storage access")
        allow.setObjectName("primary")
        allow.clicked.connect(self._grant_storage)
        layout.addWidget(allow, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        return page

    def _refresh_storage(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        try:
            snap = self.controller.storage_snapshot(active["email"])
        except Exception as exc:
            self.storage_text.setText(str(exc))
            return
        lines = [
            f"Total Google account storage used: {format_bytes(snap['total_used_bytes'])} of {format_bytes(snap['total_limit_bytes'])}",
            f"Usage percent: {snap['usage_percent'] if snap['usage_percent'] is not None else 'Unavailable'}",
            f"Google Drive: {format_bytes(snap['drive_used_bytes'])}",
            f"Drive trash: {format_bytes(snap['drive_trash_bytes'])}",
            f"Gmail: {snap['unavailable'].get('gmail', 'Unavailable')}",
            f"Photos: {snap['unavailable'].get('photos', 'Unavailable')}",
            snap["quota_note"],
        ]
        self.storage_text.setText("\n\n".join(lines))

    def _grant_storage(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        self.email_input.setText(active["email"])
        self.connect_error.setText("Google will ask for the additional storage permission.")
        self._worker = _Worker(lambda: self.controller.connect_google(active["email"], purpose="storage"))
        self._worker.ok.connect(lambda _result: self._refresh_storage())
        self._worker.err.connect(lambda message: self.storage_text.setText(message))
        self._worker.start()

    def _page_billing(self) -> QWidget:
        page, layout = self._feature("Space extension")
        self.billing_text = QLabel("")
        self.billing_text.setWordWrap(True)
        layout.addWidget(self.billing_text)
        self.billing_features = QLabel("")
        self.billing_features.setWordWrap(True)
        layout.addWidget(self.billing_features)
        pay = QPushButton("Pay Google for this space")
        pay.setObjectName("primary")
        pay.clicked.connect(self._pay_google_space)
        layout.addWidget(pay, alignment=Qt.AlignmentFlag.AlignLeft)
        accept = QPushButton("Accept EADL Services discount")
        accept.setObjectName("secondary")
        accept.clicked.connect(self._accept_space_offer)
        layout.addWidget(accept, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        return page

    def _refresh_billing(self) -> None:
        active = self.controller.active_account()
        if not active:
            self.billing_text.setText("Connect a Gmail account to see the space extension offer.")
            self.billing_features.setText("")
            return
        view = self.controller.space_extension(active["email"])
        offer = view["offer"]
        self._space_plans_url = offer["plans_url"]
        sub = self.controller.cloud_subscription(active["email"])
        status = "Accepted" if view["accepted"] else "Not accepted yet"
        cloud_line = "Cloud archive status is unavailable."
        if sub.get("available") is not False:
            cloud_line = (
                f"Cloud archive: {sub.get('plan_name')} · {format_bytes(sub.get('used_bytes'))} used"
                f" of {format_bytes(sub.get('allocated_bytes'))} · {sub.get('status')}"
            )
        self.billing_text.setText(
            "\n".join(
                [
                    offer["detail"],
                    "",
                    f"Pay Google: {offer['next_plan_name']} — {offer['next_storage_gb']} GB at ${offer['google_price']} per month.",
                    "Google bills that space. Finish the payment on Google's page.",
                    "",
                    f"EADL Services list ${offer['eadl_list']}",
                    f"EADL Services discount ${offer['eadl_discount']}",
                    f"EADL price ${offer['eadl_pay']}",
                    f"Discount status: {status}",
                    cloud_line,
                ]
            )
        )
        features = offer.get("subscription_features") or []
        self.billing_features.setText("Subscription features\n" + "\n".join(f"• {item}" for item in features))

    def _pay_google_space(self) -> None:
        QDesktopServices.openUrl(QUrl(getattr(self, "_space_plans_url", None) or GOOGLE_ONE_PLANS_URL))

    def _accept_space_offer(self) -> None:
        active = self.controller.active_account()
        if not active:
            return
        answer = QMessageBox.question(
            self,
            "EADL Services discount",
            "Accept the EADL Services discount? Google's storage plan is paid on Google's page. This app does not charge a card.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            offer = self.controller.accept_space_offer(active["email"], confirmed=True)
        except Exception as exc:
            QMessageBox.warning(self, "EADL Services discount", str(exc))
            return
        self._refresh_billing()
        self._refresh_dashboard()
        QMessageBox.information(
            self,
            "EADL Services discount",
            f"Discount accepted. EADL price ${offer['eadl_pay']}. Pay Google for the storage plan on Google's page.",
        )

    def _page_activity(self) -> QWidget:
        page, layout = self._feature("Activity history")
        self.activity_table = self._table(["Time", "Account", "Action", "Detail"])
        layout.addWidget(self.activity_table)
        return page

    def _refresh_activity(self) -> None:
        rows = [[item["ts"], item.get("account") or "", item["action"], item["detail"]] for item in self.controller.activity_feed()]
        self._fill(self.activity_table, rows)

    def _page_settings(self) -> QWidget:
        page, layout = self._feature("Settings and privacy")
        form = QFormLayout()
        self.threshold_gb = QSpinBox()
        self.threshold_gb.setRange(1, 1000)
        self.threshold_gb.setValue(1)
        self.threshold_gb.setSuffix(" GB")
        form.addRow("Cloud-archive notice threshold", self.threshold_gb)
        self.retention_days = QSpinBox()
        self.retention_days.setRange(1, 3650)
        self.retention_days.setValue(30)
        form.addRow("Cloud retention after closure (days)", self.retention_days)
        layout.addLayout(form)
        save = QPushButton("Save settings")
        save.setObjectName("primary")
        save.clicked.connect(self._save_settings)
        layout.addWidget(save, alignment=Qt.AlignmentFlag.AlignLeft)
        browser = QTextBrowser()
        browser.setPlainText(self.controller.privacy_text())
        layout.addWidget(browser)
        return page

    def _refresh_settings(self) -> None:
        settings = self.controller.settings_view()
        self.threshold_gb.setValue(max(1, int(settings["threshold_bytes"] / 1_000_000_000)))
        self.retention_days.setValue(int(settings["retention_days"]))

    def _save_settings(self) -> None:
        self.controller.update_settings(
            threshold_bytes=self.threshold_gb.value() * 1_000_000_000,
            retention_days=self.retention_days.value(),
        )
        QMessageBox.information(self, "Settings", "Settings saved on this device.")

    def _scroll(self, page: QWidget) -> QScrollArea:
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setFrameShape(QFrame.Shape.NoFrame)
        scroller.setWidget(page)
        return scroller

    def _feature(self, title: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.addWidget(self._title(title))
        return page, layout

    def _title(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("title")
        return label

    def _muted(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("muted")
        label.setWordWrap(True)
        return label

    def _card(self, title: str, value: str) -> tuple[QFrame, QLabel]:
        frame = QFrame()
        frame.setObjectName("card")
        layout = QVBoxLayout(frame)
        caption = QLabel(title)
        caption.setObjectName("muted")
        shown = QLabel(value)
        shown.setWordWrap(True)
        layout.addWidget(caption)
        layout.addWidget(shown)
        return frame, shown

    def _company_logo(self, width: int) -> QPixmap:
        path = Path(__file__).resolve().parents[1] / "resources" / "company_logo.png"
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            return pixmap
        return pixmap.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)

    def _company_banner(self) -> QWidget:
        name = QLabel("EADL MAIL CLEANER AUTOMATIC")
        name.setObjectName("title")
        return name

    def _scanner_table(self, headers: list[str]) -> QTableWidget:
        table = self._table(headers)
        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(1, 110)
        table.setColumnWidth(2, 140)
        if table.columnCount() > 3:
            header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(3, 140)
        header.setMinimumSectionSize(90)
        table.setTextElideMode(Qt.TextElideMode.ElideNone)
        return table

    def _table(self, headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.horizontalHeader().setStretchLastSection(True)
        return table

    def _fill(self, table: QTableWidget, rows: list[list[str]], check_column: int | None = None) -> None:
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                if c == check_column:
                    box = QCheckBox()
                    table.setCellWidget(r, c, box)
                else:
                    table.setItem(r, c, QTableWidgetItem(str(value)))

    def _set_checks(self, table: QTableWidget, checked: bool) -> None:
        for row in range(table.rowCount()):
            widget = table.cellWidget(row, 0)
            if isinstance(widget, QCheckBox):
                widget.setChecked(checked)

    def _checked_ids(self, table: QTableWidget, id_column: int) -> list[str]:
        ids = []
        for row in range(table.rowCount()):
            widget = table.cellWidget(row, 0)
            item = table.item(row, id_column)
            if isinstance(widget, QCheckBox) and widget.isChecked() and item:
                ids.append(item.text())
        return ids
