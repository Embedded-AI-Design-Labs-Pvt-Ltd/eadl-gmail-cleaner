"""EADL visual theme."""

NAVY = "#0B1F33"
TEAL = "#1F8A70"
BG = "#F4F7FB"
CARD = "#FFFFFF"
TEXT = "#122033"
MUTED = "#5C6B7A"
DANGER = "#B42318"
LINE = "#E1E7EF"

STYLESHEET = f"""
QMainWindow, QWidget {{
    background: {BG};
    color: {TEXT};
    font-size: 13px;
}}
QFrame#sidebar {{
    background: {NAVY};
}}
QFrame#sidebar QLabel {{
    background: transparent;
}}
QLabel#brand {{
    color: white;
    font-size: 18px;
    font-weight: 700;
}}
QLabel#brandSub {{
    color: #D5DEE8;
    font-size: 11px;
}}
QLabel#title {{
    font-size: 22px;
    font-weight: 700;
    color: {NAVY};
}}
QLabel#muted {{
    color: {MUTED};
}}
QLabel#error {{
    color: {DANGER};
}}
QFrame#card {{
    background: {CARD};
    border: 1px solid {LINE};
    border-radius: 12px;
}}
QPushButton#nav {{
    color: #D5DEE8;
    background: transparent;
    text-align: left;
    padding: 8px 12px;
    border: none;
    border-radius: 8px;
}}
QPushButton#nav:hover {{
    background: #14314D;
}}
QPushButton#nav:checked {{
    background: {TEAL};
    color: white;
}}
QPushButton#primary {{
    background: {TEAL};
    color: white;
    border: none;
    border-radius: 8px;
    padding: 10px 16px;
    font-weight: 600;
}}
QPushButton#primary:disabled {{
    background: #A8B3C0;
}}
QPushButton#secondary {{
    background: white;
    color: {NAVY};
    border: 1px solid #C9D3DF;
    border-radius: 8px;
    padding: 8px 14px;
}}
QLineEdit, QPlainTextEdit, QSpinBox {{
    background: white;
    border: 1px solid #C9D3DF;
    border-radius: 8px;
    padding: 8px;
}}
QTableWidget {{
    background: white;
    border: 1px solid {LINE};
    gridline-color: #EEF2F6;
    selection-background-color: #D7EFE8;
    selection-color: {TEXT};
}}
QHeaderView::section {{
    background: #F8FAFC;
    padding: 6px;
    border: none;
    font-weight: 600;
}}
QProgressBar {{
    border: 1px solid {LINE};
    border-radius: 6px;
    background: white;
    text-align: center;
}}
QProgressBar::chunk {{
    background: {TEAL};
}}
QTextBrowser {{
    background: white;
    border: 1px solid {LINE};
    border-radius: 8px;
}}
"""


def format_gigabytes(value, *, estimated: bool = False) -> str:
    """Folder and delete totals, always in decimal gigabytes."""
    if value is None:
        return "Unavailable"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "Unavailable"
    text = f"{number / 1_000_000_000:.2f} GB"
    if estimated:
        return f"~{text}"
    return text


def format_bytes(value) -> str:
    if value is None:
        return "Unavailable"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "Unavailable"
    units = ["B", "KB", "MB", "GB", "TB"]
    for unit in units:
        if abs(number) < 1000 or unit == "TB":
            if unit == "B":
                return f"{int(number)} B"
            return f"{number:.1f} {unit}"
        number /= 1000
    return f"{number:.1f} TB"
