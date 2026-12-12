"""Render a portrait flyer for LinkedIn and WhatsApp."""

import sys
from pathlib import Path

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QApplication


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from eadl_gmail_cleaner import copyright_lines

LOGO = ROOT / "src" / "eadl_gmail_cleaner" / "resources" / "company_logo.png"
OUT = Path(__file__).resolve().parent / "eadl-gmail-cleaner-flyer.png"
HEIGHT = 1560

NAVY = "#0B1F33"
TEAL = "#1F8A70"
INK = "#122033"
MUTED = "#5C6B7A"
CARD = "#FFFFFF"
WASH = "#F4F7FB"
WHITE = "#FFFFFF"
PALE = "#D5DEE8"


def font(size: int, bold: bool = False) -> QFont:
    face = QFont("Segoe UI", size)
    face.setBold(bold)
    return face


def fill_round(painter: QPainter, rect: QRect, radius: int, color: str) -> None:
    path = QPainterPath()
    path.addRoundedRect(float(rect.x()), float(rect.y()), float(rect.width()), float(rect.height()), radius, radius)
    painter.fillPath(path, QColor(color))


def text(
    painter: QPainter,
    value: str,
    rect: QRect,
    size: int,
    color: str,
    bold: bool = False,
    align: Qt.AlignmentFlag = Qt.AlignLeft | Qt.AlignVCenter,
) -> None:
    painter.setFont(font(size, bold))
    painter.setPen(QColor(color))
    painter.drawText(rect, align, value)


def main() -> None:
    QApplication([])
    logo = QPixmap(str(LOGO)).scaledToWidth(460, Qt.SmoothTransformation)

    image = QImage(1080, HEIGHT, QImage.Format_ARGB32)
    image.fill(QColor(NAVY))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.TextAntialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.fillRect(0, 0, 1080, 8, QColor(TEAL))

    painter.drawPixmap((1080 - logo.width()) // 2, 24, logo)
    y = 24 + logo.height() + 18

    badge = QRect(330, y, 420, 52)
    fill_round(painter, badge, 26, TEAL)
    text(painter, "FREE   ·   NO CHARGE", badge, 20, WHITE, True, Qt.AlignCenter)
    y += 68

    text(painter, "EADL Mail Cleaner", QRect(40, y, 1000, 56), 40, WHITE, True, Qt.AlignCenter)
    y += 58
    text(
        painter,
        "Download, install, enter your Gmail address, and scan.",
        QRect(50, y, 980, 32),
        18,
        PALE,
        False,
        Qt.AlignCenter,
    )
    y += 46

    steps = [
        "Download the app",
        "Install it on your computer",
        "Enter your Gmail address",
        "Scan and see what can be cleaned",
    ]
    choices = [
        ("Local move", "Keep a compressed copy on this computer."),
        ("Cloud move", "Copy it to the free demo cloud. No card."),
        ("Trash", "Move suggested mail to Gmail Trash."),
    ]
    card_top = y
    inner = y + 24
    inner += 32 + 8
    inner += len(steps) * 54
    inner += 16 + 32 + 8
    inner += len(choices) * 80
    inner += 12 + 28 + 28 + 22
    card = QRect(48, card_top, 984, inner - card_top)
    fill_round(painter, card, 28, CARD)

    y = card_top + 24
    text(painter, "START", QRect(88, y, 900, 28), 15, TEAL, True)
    y += 40
    for index, label in enumerate(steps, start=1):
        circle = QRect(88, y, 40, 40)
        fill_round(painter, circle, 20, TEAL)
        text(painter, str(index), circle, 16, WHITE, True, Qt.AlignCenter)
        text(painter, label, QRect(146, y, 820, 40), 20, INK)
        y += 54

    y += 12
    text(painter, "THEN CHOOSE", QRect(88, y, 900, 28), 15, TEAL, True)
    y += 40
    for title, detail in choices:
        row = QRect(88, y, 904, 70)
        fill_round(painter, row, 14, WASH)
        painter.fillRect(88, y, 8, 70, QColor(TEAL))
        text(painter, title, QRect(116, y + 6, 850, 26), 18, INK, True)
        text(painter, detail, QRect(116, y + 34, 850, 26), 16, MUTED)
        y += 80

    y += 12
    text(
        painter,
        "Trash can be restored in Gmail for about 30 days.",
        QRect(88, y, 904, 26),
        16,
        INK,
        False,
        Qt.AlignCenter,
    )
    y += 28
    text(
        painter,
        "The compressed copy can be restored for days or months.",
        QRect(88, y, 904, 26),
        16,
        INK,
        False,
        Qt.AlignCenter,
    )

    footer = card.bottom() + 20
    text(
        painter,
        "github.com/Embedded-AI-Design-Labs-Pvt-Ltd/eadl-gmail-cleaner",
        QRect(24, footer, 1032, 28),
        16,
        WHITE,
        True,
        Qt.AlignCenter,
    )
    notice = [
        (copyright_lines()[0], 18, WHITE, True),
        (copyright_lines()[1], 16, PALE, False),
        (copyright_lines()[2], 16, WHITE, True),
        (copyright_lines()[3], 16, PALE, False),
        (copyright_lines()[4], 16, PALE, False),
        (copyright_lines()[5], 16, PALE, False),
    ]
    block_width = max(QFontMetrics(font(size, bold)).horizontalAdvance(value) for value, size, _color, bold in notice)
    left = (1080 - block_width) // 2
    line_top = footer + 40
    for index, (value, size, color, bold) in enumerate(notice):
        text(
            painter,
            value,
            QRect(left, line_top + index * 32, block_width, 28),
            size,
            color,
            bold,
            Qt.AlignLeft | Qt.AlignVCenter,
        )

    painter.end()
    bottom = line_top + len(notice) * 32 + 20
    if bottom > HEIGHT:
        raise SystemExit(f"flyer overflow: {bottom}")
    image = image.copy(0, 0, 1080, bottom)
    image.save(str(OUT))
    print(f"saved {OUT} height={bottom}")


if __name__ == "__main__":
    main()
