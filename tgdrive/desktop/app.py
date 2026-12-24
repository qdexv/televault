from __future__ import annotations

import asyncio
import os
import shutil
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path

from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets

from tgdrive.config import APP_NAME, ConfigStore
from tgdrive.controller import DriveController
from tgdrive.desktop.wizard import SetupWizard, TutorialDialog
from tgdrive.index import FileEntry, normalize_path
from tgdrive.telegram_backend import (
    ensure_authorized_client,
    ensure_private_channel,
    is_valid_api_id,
)

_INSTANCE_SOCKET_NAME = "televault-desktop-v1"
_FILETIME_EPOCH_DIFF = 116444736000000000

_APP_QSS = """
QMainWindow, QDialog, QMessageBox, QInputDialog {
    background-color: #ffffff;
    color: #0f172a;
    font-family: "Segoe UI", -apple-system, sans-serif;
    font-size: 13px;
}
QLabel {
    color: #0f172a;
    background: transparent;
}
QWidget#Sidebar {
    background-color: #f3f7fc;
    border-right: 1px solid #e6edf5;
}
QLabel#BrandTitle {
    color: #0f172a;
    font-size: 16px;
    font-weight: 700;
    letter-spacing: -0.3px;
}
QPushButton#UploadCta {
    background-color: #0f78f0;
    border: none;
    border-radius: 10px;
    color: #ffffff;
    font-size: 13.5px;
    font-weight: 600;
    padding: 9px 14px;
}
QPushButton#UploadCta:hover {
    background-color: #0a68d6;
}
QPushButton#NavBtn {
    background-color: transparent;
    border: none;
    border-radius: 9px;
    color: #334155;
    font-size: 13px;
    font-weight: 500;
    padding: 9px 12px;
    text-align: left;
}
QPushButton#NavBtn:hover {
    background-color: #e8eff8;
    color: #0f172a;
}
QPushButton#NavBtn:checked {
    background-color: #dcebfd;
    color: #0f172a;
    font-weight: 600;
}
QPushButton#SidebarPillBtn {
    background-color: #ffffff;
    border: 1px solid #dce5f0;
    border-radius: 7px;
    color: #1e293b;
    font-size: 11.5px;
    font-weight: 600;
    padding: 5px 10px;
}
QPushButton#SidebarPillBtn:hover {
    background-color: #f8fafc;
    border-color: #bfdbfe;
}
QPushButton#SidebarPillBtn:disabled {
    color: #94a3b8;
    background-color: #f1f5f9;
}
QLineEdit#SearchBar {
    background-color: #f5f7fb;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    padding: 7px 14px;
    color: #0f172a;
    font-size: 13px;
}
QLineEdit#SearchBar:focus {
    background-color: #ffffff;
    border-color: #60a5fa;
}
QPushButton#IconBtn {
    background-color: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 9px;
    color: #334155;
    padding: 6px 11px;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#IconBtn:hover {
    background-color: #f8fafc;
    border-color: #cbd5e1;
}
QPushButton#LinkBtn {
    background: transparent;
    border: none;
    color: #1d7afc;
    font-size: 12.5px;
    font-weight: 600;
    padding: 3px 6px;
}
QPushButton#LinkBtn:hover {
    text-decoration: underline;
}
QPushButton#CrumbBtn {
    background: transparent;
    border: none;
    border-radius: 6px;
    color: #64748b;
    padding: 3px 7px;
    font-size: 12.5px;
    font-weight: 500;
}
QPushButton#CrumbBtn:hover {
    background-color: #f1f5f9;
    color: #0f172a;
}
QFrame#FolderCard {
    background-color: #ffffff;
    border: 1px solid #e6ecf3;
    border-radius: 14px;
}
QFrame#FolderCard:hover {
    background-color: #fafcff;
    border-color: #93c5fd;
}
QPushButton#CardMenuBtn {
    background: transparent;
    border: none;
    border-radius: 6px;
    color: #64748b;
    font-weight: 700;
    font-size: 14px;
    padding: 2px 6px;
}
QPushButton#CardMenuBtn:hover {
    background-color: #f1f5f9;
    color: #0f172a;
}
QWidget#TransferStrip {
    background-color: #eff6ff;
    border: 1px solid #bfdbfe;
    border-radius: 12px;
}
QTableWidget {
    background-color: #ffffff;
    border: 1px solid #e6ecf3;
    border-radius: 12px;
    gridline-color: transparent;
    selection-background-color: #eef5ff;
    selection-color: #0f172a;
    color: #0f172a;
    outline: 0;
}
QTableWidget::item {
    padding: 6px 10px;
    border-bottom: 1px solid #f1f5f9;
}
QTableWidget::item:hover {
    background-color: #f8fbff;
}
QTableWidget::item:selected {
    background-color: #eef5ff;
    color: #0f172a;
}
QHeaderView::section {
    background-color: #f8fafc;
    color: #64748b;
    font-weight: 600;
    font-size: 12px;
    border: none;
    border-bottom: 1px solid #e6ecf3;
    padding: 10px 10px;
}
QHeaderView::section:first {
    border-top-left-radius: 11px;
}
QHeaderView::section:last {
    border-top-right-radius: 11px;
}
QLineEdit, QSpinBox, QComboBox {
    background-color: #ffffff;
    border: 1px solid #d1d5db;
    border-radius: 8px;
    padding: 6px 10px;
    color: #0f172a;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border-color: #0f78f0;
}
QPushButton {
    background-color: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 500;
    color: #0f172a;
}
QPushButton:hover {
    background-color: #f8fafc;
}
QPushButton:disabled {
    color: #94a3b8;
    background-color: #f8fafc;
}
QPushButton#PrimaryBtn {
    background-color: #0f78f0;
    border-color: #0f78f0;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover {
    background-color: #0a68d6;
}
QPlainTextEdit {
    background-color: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    padding: 10px;
    font-family: Consolas, "Courier New", monospace;
    font-size: 12px;
    color: #1e293b;
}
QProgressBar {
    border: none;
    background-color: #dbeafe;
    border-radius: 4px;
    height: 7px;
}
QProgressBar::chunk {
    background-color: #0f78f0;
    border-radius: 4px;
}
QMenu {
    background-color: #ffffff;
    color: #0f172a;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    padding: 5px;
}
QMenu::item {
    padding: 7px 18px;
    border-radius: 6px;
}
QMenu::item:selected {
    background-color: #eef5ff;
    color: #0f78f0;
}
QMenu::separator {
    height: 1px;
    background: #f1f5f9;
    margin: 4px 6px;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #cbd5e1;
    border-radius: 4px;
    min-height: 24px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""


def _format_size(n: int) -> str:
    if n <= 0:
        return "0 B"
    val = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024 or unit == "TB":
            return f"{int(val)} B" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024
    return f"{n} B"


def _format_filetime(ft: int) -> str:
    if ft <= _FILETIME_EPOCH_DIFF:
        return "—"
    ts = (ft - _FILETIME_EPOCH_DIFF) / 10_000_000.0
    return time.strftime("%b %d, %Y, %I:%M %p", time.localtime(ts))


def _load_hero_banner_pixmap() -> QtGui.QPixmap | None:
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "tgdrive" / "desktop" / "assets" / "hero_banner.png")
        candidates.append(Path(meipass) / "hero_banner.png")
    candidates.append(Path(__file__).resolve().parent / "assets" / "hero_banner.png")
    for p in candidates:
        if p.exists():
            pm = QtGui.QPixmap(str(p))
            if not pm.isNull():
                return pm
    return None


@lru_cache(maxsize=16)
def _nav_icon(kind: str, active: bool = False) -> QtGui.QIcon:
    pm = QtGui.QPixmap(18, 18)
    pm.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    col = QtGui.QColor("#0f78f0" if active else "#475569")
    p.setPen(QtGui.QPen(col, 1.7, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap, QtCore.Qt.PenJoinStyle.RoundJoin))
    if kind == "vault":
        p.drawRoundedRect(2, 4, 14, 11, 2, 2)
        p.drawLine(2, 7, 8, 7)
        p.drawLine(6, 4, 8, 7)
    elif kind == "recent":
        p.drawEllipse(2, 2, 14, 14)
        p.drawLine(9, 5, 9, 9)
        p.drawLine(9, 9, 12, 11)
    elif kind == "transfers":
        p.drawLine(6, 3, 6, 14)
        p.drawLine(3, 6, 6, 3)
        p.drawLine(9, 6, 6, 3)
        p.drawLine(12, 15, 12, 4)
        p.drawLine(9, 12, 12, 15)
        p.drawLine(15, 12, 12, 15)
    elif kind == "logs":
        p.drawRoundedRect(3, 2, 12, 14, 2, 2)
        p.drawLine(6, 6, 12, 6)
        p.drawLine(6, 9, 12, 9)
        p.drawLine(6, 12, 10, 12)
    elif kind == "search":
        p.drawEllipse(3, 3, 9, 9)
        p.drawLine(10.8, 10.8, 15, 15)
    p.end()
    return QtGui.QIcon(pm)


@lru_cache(maxsize=16)
def _glossy_folder_pixmap(variant: int = 0) -> QtGui.QPixmap:
    palettes = [
        ("#60a5fa", "#2563eb", "#93c5fd"),
        ("#fcd34d", "#f59e0b", "#fde68a"),
        ("#a78bfa", "#7c3aed", "#c4b5fd"),
        ("#34d399", "#059669", "#6ee7b7"),
    ]
    top_hex, bot_hex, tab_hex = palettes[variant % len(palettes)]
    pm = QtGui.QPixmap(46, 38)
    pm.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(tab_hex))
    p.drawRoundedRect(2, 3, 19, 10, 4, 4)

    grad = QtGui.QLinearGradient(0, 7, 0, 36)
    grad.setColorAt(0.0, QtGui.QColor(top_hex))
    grad.setColorAt(1.0, QtGui.QColor(bot_hex))
    p.setBrush(grad)
    p.drawRoundedRect(2, 7, 42, 28, 7, 7)

    p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 190), 1.6))
    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    kind = variant % 4
    if kind == 0:
        p.drawRoundedRect(17, 14, 12, 14, 2, 2)
        p.drawLine(20, 19, 26, 19)
        p.drawLine(20, 23, 25, 23)
    elif kind == 1:
        p.drawRoundedRect(16, 15, 14, 11, 2, 2)
        p.drawEllipse(24, 17, 2.5, 2.5)
        p.drawLine(17, 24, 21, 20)
        p.drawLine(21, 20, 25, 24)
    elif kind == 2:
        p.setBrush(QtGui.QColor(255, 255, 255, 220))
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(20, 16), QtCore.QPointF(28, 21), QtCore.QPointF(20, 26)]))
    else:
        p.drawLine(17, 18, 23, 15)
        p.drawLine(23, 15, 29, 18)
        p.drawLine(29, 18, 23, 21)
        p.drawLine(23, 21, 17, 18)
        p.drawLine(17, 22, 23, 25)
        p.drawLine(23, 25, 29, 22)

    p.end()
    return pm


def _entry_category(name: str, is_dir: bool) -> str:
    if is_dir:
        return "dir"
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        return "pdf"
    if ext in {".xlsx", ".xls", ".csv"}:
        return "sheet"
    if ext in {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"}:
        return "video"
    if ext in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico"}:
        return "image"
    if ext in {".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac"}:
        return "audio"
    if ext in {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"}:
        return "archive"
    if ext in {".py", ".js", ".ts", ".json", ".html", ".css", ".cpp", ".c", ".go", ".rs", ".sh", ".yml", ".yaml", ".toml"}:
        return "code"
    return "doc"


@lru_cache(maxsize=24)
def _file_badge_icon(cat: str) -> QtGui.QIcon:
    pm = QtGui.QPixmap(28, 28)
    pm.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

    if cat == "dir":
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#60a5fa"))
        p.drawRoundedRect(2, 4, 12, 6, 3, 3)
        p.setBrush(QtGui.QColor("#2563eb"))
        p.drawRoundedRect(2, 7, 24, 17, 5, 5)
    elif cat == "pdf":
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#ef4444"))
        p.drawRoundedRect(2, 2, 24, 24, 6, 6)
        p.setPen(QtGui.QColor("#ffffff"))
        f = QtGui.QFont("Segoe UI", 7)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QtCore.QRect(2, 2, 24, 24), QtCore.Qt.AlignmentFlag.AlignCenter, "PDF")
    elif cat == "sheet":
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#16a34a"))
        p.drawRoundedRect(2, 2, 24, 24, 6, 6)
        p.setPen(QtGui.QColor("#ffffff"))
        f = QtGui.QFont("Segoe UI", 9)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QtCore.QRect(2, 2, 24, 24), QtCore.Qt.AlignmentFlag.AlignCenter, "X")
    elif cat == "video":
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#7c3aed"))
        p.drawRoundedRect(2, 2, 24, 24, 6, 6)
        p.setBrush(QtGui.QColor("#ffffff"))
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(11, 8), QtCore.QPointF(20, 14), QtCore.QPointF(11, 20)]))
    elif cat == "image":
        grad = QtGui.QLinearGradient(0, 2, 0, 26)
        grad.setColorAt(0.0, QtGui.QColor("#38bdf8"))
        grad.setColorAt(1.0, QtGui.QColor("#0284c7"))
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(2, 2, 24, 24, 6, 6)
        p.setBrush(QtGui.QColor("#fef08a"))
        p.drawEllipse(17, 6, 4.5, 4.5)
        p.setBrush(QtGui.QColor("#065f46"))
        p.drawPolygon(QtGui.QPolygonF([
            QtCore.QPointF(3, 24), QtCore.QPointF(11, 13), QtCore.QPointF(17, 20),
            QtCore.QPointF(20, 16), QtCore.QPointF(25, 24),
        ]))
    elif cat == "archive":
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#f59e0b"))
        p.drawRoundedRect(2, 2, 24, 24, 6, 6)
        p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 1.8))
        p.drawLine(14, 5, 14, 23)
        p.drawLine(11, 9, 17, 9)
        p.drawLine(11, 14, 17, 14)
        p.drawLine(11, 19, 17, 19)
    elif cat == "audio":
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#ec4899"))
        p.drawRoundedRect(2, 2, 24, 24, 6, 6)
        p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2.0))
        p.drawLine(12, 18, 12, 9)
        p.drawLine(12, 9, 19, 8)
        p.drawLine(19, 8, 19, 16)
    elif cat == "code":
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#0284c7"))
        p.drawRoundedRect(2, 2, 24, 24, 6, 6)
        p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 1.9, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
        p.drawLine(10, 10, 6.5, 14)
        p.drawLine(6.5, 14, 10, 18)
        p.drawLine(18, 10, 21.5, 14)
        p.drawLine(21.5, 14, 18, 18)
    else:
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#475569"))
        p.drawRoundedRect(2, 2, 24, 24, 6, 6)
        p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 1.7))
        p.drawLine(8, 10, 20, 10)
        p.drawLine(8, 14, 20, 14)
        p.drawLine(8, 18, 16, 18)

    p.end()
    return QtGui.QIcon(pm)


def build_tray_icon() -> QtGui.QIcon:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "televault.ico"
        if bundled.exists():
            return QtGui.QIcon(str(bundled))
    dev_ico = Path(__file__).resolve().parent.parent.parent / "build_tools" / "televault.ico"
    if dev_ico.exists():
        return QtGui.QIcon(str(dev_ico))
    icon = QtGui.QIcon()
    for size in (16, 24, 32, 48, 64):
        pm = QtGui.QPixmap(size, size)
        pm.fill(QtCore.Qt.GlobalColor.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        scale = size / 64.0
        p.scale(scale, scale)
        p.setBrush(QtGui.QColor("#0f78f0"))
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.drawRoundedRect(4, 8, 56, 48, 12, 12)
        p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 4))
        p.drawLine(14, 38, 50, 38)
        p.setBrush(QtGui.QColor("#ffffff"))
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.drawEllipse(16, 44, 7, 7)
        p.drawEllipse(27, 44, 7, 7)
        p.end()
        icon.addPixmap(pm)
    return icon


class _HeroBannerWidget(QtWidgets.QWidget):

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(130)
        self._pixmap = _load_hero_banner_pixmap()
        self._title = "Your private cloud"
        self._subtitle = "0 B stored  ·  0 files"

    def set_summary(self, subtitle: str) -> None:
        self._subtitle = subtitle
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)

        rect = QtCore.QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QtGui.QPainterPath()
        path.addRoundedRect(rect, 16, 16)
        p.setClipPath(path)

        if self._pixmap is not None and not self._pixmap.isNull():
            scaled = self._pixmap.scaledToHeight(
                int(self.height()),
                QtCore.Qt.TransformationMode.SmoothTransformation,
            )
            x = max(0, self.width() - scaled.width())
            if x > 0:
                left_strip = scaled.copy(0, 0, min(24, scaled.width()), scaled.height())
                p.drawPixmap(QtCore.QRect(0, 0, int(x) + 4, int(self.height())), left_strip)
            p.drawPixmap(int(x), 0, scaled)
        else:
            grad = QtGui.QLinearGradient(0, 0, self.width(), self.height())
            grad.setColorAt(0.0, QtGui.QColor("#e1effe"))
            grad.setColorAt(0.55, QtGui.QColor("#cde4fe"))
            grad.setColorAt(1.0, QtGui.QColor("#99cafe"))
            p.fillRect(rect, grad)

        p.setPen(QtGui.QColor("#0f172a"))
        f_title = QtGui.QFont("Segoe UI", 17)
        f_title.setBold(True)
        p.setFont(f_title)
        p.drawText(QtCore.QRect(30, 32, int(self.width() * 0.6), 34), QtCore.Qt.AlignmentFlag.AlignVCenter, self._title)

        p.setPen(QtGui.QColor("#334155"))
        f_sub = QtGui.QFont("Segoe UI", 10)
        f_sub.setWeight(QtGui.QFont.Weight.Medium)
        p.setFont(f_sub)
        p.drawText(QtCore.QRect(30, 68, int(self.width() * 0.6), 24), QtCore.Qt.AlignmentFlag.AlignVCenter, self._subtitle)

        p.setClipping(False)
        p.setPen(QtGui.QPen(QtGui.QColor("#cfe2fa"), 1))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 16, 16)
        p.end()


class _FolderCard(QtWidgets.QFrame):
    clicked = QtCore.Signal(object)
    menuRequested = QtCore.Signal(object, QtCore.QPoint)

    def __init__(self, entry: FileEntry, item_count: int, variant: int, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("FolderCard")
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(160)
        self.setFixedHeight(106)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 12, 12)
        lay.setSpacing(6)

        top = QtWidgets.QHBoxLayout()
        icon_lbl = QtWidgets.QLabel()
        icon_lbl.setPixmap(_glossy_folder_pixmap(variant))
        top.addWidget(icon_lbl)
        top.addStretch()

        menu_btn = QtWidgets.QPushButton("···")
        menu_btn.setObjectName("CardMenuBtn")
        menu_btn.setFixedSize(26, 24)
        menu_btn.clicked.connect(
            lambda: self.menuRequested.emit(
                self.entry,
                menu_btn.mapToGlobal(QtCore.QPoint(0, menu_btn.height())),
            )
        )
        top.addWidget(menu_btn)
        lay.addLayout(top)

        name_lbl = QtWidgets.QLabel(entry.name)
        name_lbl.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #0f172a;")
        lay.addWidget(name_lbl)

        count_txt = f"{item_count:,} files" if item_count != 1 else "1 file"
        if item_count == 0:
            count_txt = "Empty folder"
        sub_lbl = QtWidgets.QLabel(count_txt)
        sub_lbl.setStyleSheet("font-size: 11.5px; color: #64748b;")
        lay.addWidget(sub_lbl)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.clicked.emit(self.entry)
        elif event.button() == QtCore.Qt.MouseButton.RightButton:
            self.menuRequested.emit(self.entry, event.globalPosition().toPoint())
        super().mousePressEvent(event)


class _Signals(QtCore.QObject):
    done = QtCore.Signal(object)
    error = QtCore.Signal(str)


class _Task(QtCore.QRunnable):
    def __init__(self, fn) -> None:
        super().__init__()
        self.fn = fn
        self.signals = _Signals()

    def run(self) -> None:
        try:
            res = self.fn()
            self.signals.done.emit(res)
        except Exception as exc:
            self.signals.error.emit(str(exc))


class _FileDropTable(QtWidgets.QTableWidget):
    pathsDropped = QtCore.Signal(list)

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.setAcceptDrops(True)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.DropOnly)
        self.setShowGrid(False)
        self.setIconSize(QtCore.QSize(22, 22))
        self.verticalHeader().setDefaultSectionSize(38)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextElideMode(QtCore.Qt.TextElideMode.ElideRight)
        self.setWordWrap(False)

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QtGui.QDragMoveEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QtGui.QDropEvent) -> None:
        if event.mimeData().hasUrls():
            local_paths = [
                Path(url.toLocalFile())
                for url in event.mimeData().urls()
                if url.isLocalFile()
            ]
            if local_paths:
                self.pathsDropped.emit(local_paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class LoginDialog(QtWidgets.QDialog):

    def __init__(self, store: ConfigStore, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("Sign in to TeleVault")
        self.setMinimumWidth(440)
        cfg = store.load()

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        hint = QtWidgets.QLabel(
            "Enter your Telegram API ID and API Hash from https://my.telegram.org."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #64748b;")
        layout.addWidget(hint)

        form = QtWidgets.QFormLayout()
        self.api_id_edit = QtWidgets.QLineEdit(str(cfg.api_id or ""))
        self.api_hash_edit = QtWidgets.QLineEdit(cfg.api_hash or "")
        self.phone_edit = QtWidgets.QLineEdit()
        self.phone_edit.setPlaceholderText("+1...")
        self.code_edit = QtWidgets.QLineEdit()
        self.code_edit.setPlaceholderText("Code sent by Telegram")
        self.code_edit.setEnabled(False)
        self.pw_edit = QtWidgets.QLineEdit()
        self.pw_edit.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.pw_edit.setPlaceholderText("Only if 2FA is enabled")
        self.pw_edit.setEnabled(False)

        form.addRow("API ID", self.api_id_edit)
        form.addRow("API Hash", self.api_hash_edit)
        form.addRow("Phone", self.phone_edit)
        form.addRow("Login Code", self.code_edit)
        form.addRow("2FA Password", self.pw_edit)
        layout.addLayout(form)

        self.status_lbl = QtWidgets.QLabel("")
        self.status_lbl.setStyleSheet("color: #b91c1c;")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

        btns = QtWidgets.QHBoxLayout()
        self.send_code_btn = QtWidgets.QPushButton("Send Code")
        self.send_code_btn.setObjectName("PrimaryBtn")
        self.sign_in_btn = QtWidgets.QPushButton("Sign In")
        self.sign_in_btn.setObjectName("PrimaryBtn")
        self.sign_in_btn.setEnabled(False)
        cancel_btn = QtWidgets.QPushButton("Cancel")
        btns.addStretch()
        btns.addWidget(cancel_btn)
        btns.addWidget(self.send_code_btn)
        btns.addWidget(self.sign_in_btn)
        layout.addLayout(btns)

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._client = None

        cancel_btn.clicked.connect(self.reject)
        self.send_code_btn.clicked.connect(self._on_send_code)
        self.sign_in_btn.clicked.connect(self._on_sign_in)

    def _run_coro(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=60)

    def _on_send_code(self) -> None:
        raw_id = self.api_id_edit.text().strip()
        api_hash = self.api_hash_edit.text().strip()
        phone = self.phone_edit.text().strip()
        if not raw_id.isdigit() or not is_valid_api_id(int(raw_id)):
            self.status_lbl.setText("API ID must be a positive 32-bit integer.")
            return
        if not api_hash or not phone:
            self.status_lbl.setText("API Hash and Phone number are required.")
            return

        cfg = self.store.load()
        cfg.api_id = int(raw_id)
        cfg.api_hash = api_hash
        self.store.save(cfg)
        self.send_code_btn.setEnabled(False)
        self.status_lbl.setStyleSheet("color: #64748b;")
        self.status_lbl.setText("Connecting and sending Telegram code...")

        async def _send():
            from telethon import TelegramClient

            client = TelegramClient(str(self.store.session_path), int(raw_id), api_hash)
            await client.connect()
            if await client.is_user_authorized():
                await ensure_private_channel(client, self.store, cfg)
                await client.disconnect()
                return "ALREADY_AUTH"
            await client.send_code_request(phone)
            self._client = client
            return "CODE_SENT"

        try:
            res = self._run_coro(_send())
            if res == "ALREADY_AUTH":
                self.accept()
                return
            self.code_edit.setEnabled(True)
            self.pw_edit.setEnabled(True)
            self.sign_in_btn.setEnabled(True)
            self.status_lbl.setText("Code sent. Enter the code from Telegram.")
            self.code_edit.setFocus()
        except Exception as exc:
            self.send_code_btn.setEnabled(True)
            self.status_lbl.setStyleSheet("color: #b91c1c;")
            self.status_lbl.setText(str(exc))

    def _on_sign_in(self) -> None:
        if self._client is None:
            return
        phone = self.phone_edit.text().strip()
        code = self.code_edit.text().strip()
        pw = self.pw_edit.text()
        if not code:
            self.status_lbl.setText("Enter the login code.")
            return

        async def _finish():
            from telethon.errors import SessionPasswordNeededError

            cfg = self.store.load()
            try:
                await self._client.sign_in(phone=phone, code=code)
            except SessionPasswordNeededError:
                if not pw:
                    raise RuntimeError("2FA password required. Enter it above and click Sign In.")
                await self._client.sign_in(password=pw)
            await ensure_private_channel(self._client, self.store, cfg)
            await self._client.disconnect()

        try:
            self._run_coro(_finish())
            self.accept()
        except Exception as exc:
            self.status_lbl.setStyleSheet("color: #b91c1c;")
            self.status_lbl.setText(str(exc))

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self._client is not None:
            try:
                self._run_coro(self._client.disconnect())
            except Exception:
                pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        super().closeEvent(event)


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, controller: DriveController, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle(f"{APP_NAME} Settings")
        self.setMinimumWidth(470)
        s = controller.status_snapshot()

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        form = QtWidgets.QFormLayout()
        form.setSpacing(10)

        self.drive_combo = QtWidgets.QComboBox()
        for letter in ("T:", "U:", "V:", "W:", "X:", "Y:", "Z:"):
            self.drive_combo.addItem(letter)
        self.drive_combo.setCurrentText(s["drive_letter"] or "T:")

        self.channel_edit = QtWidgets.QLineEdit(s["channel_title"] or APP_NAME)

        cache_row = QtWidgets.QHBoxLayout()
        self.cache_dir_edit = QtWidgets.QLineEdit(s["cache_dir"] or "")
        browse_btn = QtWidgets.QPushButton("Browse")
        browse_btn.clicked.connect(self._browse_cache)
        cache_row.addWidget(self.cache_dir_edit, 1)
        cache_row.addWidget(browse_btn)

        self.auto_evict_cb = QtWidgets.QCheckBox("Zero local cache (auto-delete temp files after upload/read)")
        self.auto_evict_cb.setChecked(bool(s.get("auto_evict", True)))

        self.zip_files_cb = QtWidgets.QCheckBox("Store files as .zip on Telegram (shows normally on PC)")
        self.zip_files_cb.setChecked(bool(s.get("zip_files", True)))

        self.cache_mb_spin = QtWidgets.QSpinBox()
        self.cache_mb_spin.setRange(0, 65536)
        self.cache_mb_spin.setSingleStep(128)
        self.cache_mb_spin.setValue(int(s.get("cache_max_mb", 0)))

        self.workers_spin = QtWidgets.QSpinBox()
        self.workers_spin.setRange(1, 12)
        self.workers_spin.setValue(int(s.get("upload_workers", 8)))

        self.chunks_spin = QtWidgets.QSpinBox()
        self.chunks_spin.setRange(1, 16)
        self.chunks_spin.setValue(int(s.get("chunk_concurrency", 12)))

        form.addRow("Drive Letter", self.drive_combo)
        form.addRow("Channel Title", self.channel_edit)
        form.addRow("Staging Folder", cache_row)
        form.addRow("Cache Limit (MB)", self.cache_mb_spin)
        form.addRow("", self.auto_evict_cb)
        form.addRow("", self.zip_files_cb)
        form.addRow("Parallel Workers", self.workers_spin)
        form.addRow("Parallel Chunks/File", self.chunks_spin)
        layout.addLayout(form)

        info = QtWidgets.QLabel(
            f"Account API ID: {s.get('api_id') or '—'}   |   "
            f"Channel ID: {s.get('channel_id') or '—'}   |   "
            f"Crypto: {s.get('crypto_backend')}"
        )
        info.setStyleSheet("color: #64748b; font-size: 11.5px; margin-top: 4px;")
        layout.addWidget(info)

        btns = QtWidgets.QHBoxLayout()
        cancel_btn = QtWidgets.QPushButton("Cancel")
        save_btn = QtWidgets.QPushButton("Save")
        save_btn.setObjectName("PrimaryBtn")
        btns.addStretch()
        btns.addWidget(cancel_btn)
        btns.addWidget(save_btn)
        layout.addLayout(btns)

        cancel_btn.clicked.connect(self.reject)
        save_btn.clicked.connect(self._save)

    def _browse_cache(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            "Select Temp Staging Folder",
            self.cache_dir_edit.text() or "D:\\",
        )
        if folder:
            self.cache_dir_edit.setText(folder)

    def _save(self) -> None:
        self.controller.update_settings(
            drive_letter=self.drive_combo.currentText(),
            channel_title=self.channel_edit.text().strip(),
            cache_dir=self.cache_dir_edit.text().strip(),
            cache_max_mb=self.cache_mb_spin.value(),
            auto_evict=self.auto_evict_cb.isChecked(),
            zip_files=self.zip_files_cb.isChecked(),
            upload_workers=self.workers_spin.value(),
            chunk_concurrency=self.chunks_spin.value(),
        )
        self.accept()


class TgDriveDesktopWindow(QtWidgets.QMainWindow):

    def __init__(
        self,
        controller: DriveController,
        *,
        auto_mount: bool = True,
        start_hidden: bool = False,
    ) -> None:
        super().__init__()
        self.controller = controller
        self._current_path = "/"
        self._view_mode = "vault"
        self._last_log_id = 0
        self._tray_notified_once = False
        self._force_quit = False
        self._pool = QtCore.QThreadPool.globalInstance()
        self._active_tasks: set[_Task] = set()

        self.setWindowTitle(APP_NAME)
        self.resize(1180, 790)
        self.setMinimumSize(940, 620)
        self._icon = build_tray_icon()
        self.setWindowIcon(self._icon)

        self._build_ui()
        self._build_tray()
        self._start_timers()

        self._refresh_status()
        self._load_directory("/")

        self._run_async(
            self._startup_connect_and_mount(auto_mount),
            on_done=lambda _: (self._refresh_status(), self._load_directory(self._current_path)),
            on_error=lambda err: self._append_status_note(f"Startup warning: {err}"),
        )

        if start_hidden:
            self.hide()

    def _startup_connect_and_mount(self, auto_mount: bool):
        def _job():
            if self.controller.is_telegram_configured():
                self.controller.start_telegram()
                if auto_mount:
                    self.controller.mount()
            return True

        return _job

    def _build_ui(self) -> None:
        central = QtWidgets.QWidget()
        shell = QtWidgets.QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        sidebar = QtWidgets.QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(218)
        sbox = QtWidgets.QVBoxLayout(sidebar)
        sbox.setContentsMargins(16, 16, 16, 14)
        sbox.setSpacing(12)

        brand_row = QtWidgets.QHBoxLayout()
        brand_row.setSpacing(9)
        brand_logo = QtWidgets.QLabel()
        brand_logo.setPixmap(self._icon.pixmap(26, 26))
        brand_logo.setFixedSize(28, 28)
        brand_title = QtWidgets.QLabel(APP_NAME)
        brand_title.setObjectName("BrandTitle")
        brand_row.addWidget(brand_logo)
        brand_row.addWidget(brand_title)
        brand_row.addStretch()
        sbox.addLayout(brand_row)

        up_files_btn = QtWidgets.QPushButton("+  Upload files")
        up_files_btn.setObjectName("UploadCta")
        up_files_btn.setMinimumHeight(40)
        up_files_btn.clicked.connect(self._upload_files_dialog)
        sbox.addWidget(up_files_btn)

        sbox.addSpacing(4)
        nav_col = QtWidgets.QVBoxLayout()
        nav_col.setSpacing(4)

        self.nav_vault_btn = QtWidgets.QPushButton("My vault")
        self.nav_vault_btn.setObjectName("NavBtn")
        self.nav_vault_btn.setCheckable(True)
        self.nav_vault_btn.setChecked(True)
        self.nav_vault_btn.clicked.connect(lambda: self._switch_view("vault"))

        self.nav_recent_btn = QtWidgets.QPushButton("Recent")
        self.nav_recent_btn.setObjectName("NavBtn")
        self.nav_recent_btn.setCheckable(True)
        self.nav_recent_btn.clicked.connect(lambda: self._switch_view("recent"))

        self.nav_transfers_btn = QtWidgets.QPushButton("Transfers")
        self.nav_transfers_btn.setObjectName("NavBtn")
        self.nav_transfers_btn.setCheckable(True)
        self.nav_transfers_btn.clicked.connect(lambda: self._switch_view("transfers"))

        self.nav_logs_btn = QtWidgets.QPushButton("Activity Logs")
        self.nav_logs_btn.setObjectName("NavBtn")
        self.nav_logs_btn.setCheckable(True)
        self.nav_logs_btn.clicked.connect(lambda: self._switch_view("logs"))

        for btn in (self.nav_vault_btn, self.nav_recent_btn, self.nav_transfers_btn, self.nav_logs_btn):
            nav_col.addWidget(btn)
        sbox.addLayout(nav_col)
        self._sync_nav_icons()

        sbox.addStretch()

        conn_row = QtWidgets.QHBoxLayout()
        conn_row.setSpacing(7)
        self.tg_dot = QtWidgets.QLabel("●")
        self.tg_dot.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.tg_pill = QtWidgets.QLabel("Connecting...")
        self.tg_pill.setStyleSheet("color: #475569; font-size: 12px; font-weight: 500;")
        conn_row.addWidget(self.tg_dot)
        conn_row.addWidget(self.tg_pill, 1)
        sbox.addLayout(conn_row)

        mount_row = QtWidgets.QHBoxLayout()
        mount_row.setSpacing(6)
        self.mount_btn = QtWidgets.QPushButton("Mount")
        self.mount_btn.setObjectName("SidebarPillBtn")
        self.mount_btn.clicked.connect(self._toggle_mount)
        self.open_drive_btn = QtWidgets.QPushButton("Open T:\\")
        self.open_drive_btn.setObjectName("SidebarPillBtn")
        self.open_drive_btn.clicked.connect(self._open_drive_in_explorer)
        mount_row.addWidget(self.mount_btn, 1)
        mount_row.addWidget(self.open_drive_btn, 1)
        sbox.addLayout(mount_row)

        acct_row = QtWidgets.QHBoxLayout()
        acct_row.setSpacing(9)
        self.avatar_lbl = QtWidgets.QLabel("TV")
        self.avatar_lbl.setFixedSize(28, 28)
        self.avatar_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.avatar_lbl.setStyleSheet(
            "background-color: #0f78f0; color: #ffffff; border-radius: 14px; font-size: 11px; font-weight: 700;"
        )
        self.channel_lbl = QtWidgets.QLabel("TG Drive")
        self.channel_lbl.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #0f172a;")
        tray_btn = QtWidgets.QPushButton("To Tray")
        tray_btn.setObjectName("SidebarPillBtn")
        tray_btn.setToolTip("Hide to system tray (keeps running in background)")
        tray_btn.clicked.connect(self.hide_to_tray)
        acct_row.addWidget(self.avatar_lbl)
        acct_row.addWidget(self.channel_lbl, 1)
        acct_row.addWidget(tray_btn)
        sbox.addLayout(acct_row)

        shell.addWidget(sidebar)

        main_col = QtWidgets.QWidget()
        mbox = QtWidgets.QVBoxLayout(main_col)
        mbox.setContentsMargins(28, 16, 28, 14)
        mbox.setSpacing(14)

        topbar = QtWidgets.QHBoxLayout()
        topbar.setSpacing(8)
        self.search_edit = QtWidgets.QLineEdit()
        self.search_edit.setObjectName("SearchBar")
        self.search_edit.setPlaceholderText("Search files and folders, TG-ID, SHA-256, #msg...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.addAction(
            _nav_icon("search", False),
            QtWidgets.QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_edit.setMinimumWidth(340)
        self.search_edit.setMaximumWidth(480)
        self.search_edit.setFixedHeight(38)
        self.search_edit.textChanged.connect(self._on_search_changed)
        topbar.addWidget(self.search_edit)
        topbar.addStretch()

        sync_btn = QtWidgets.QPushButton("Sync")
        sync_btn.setObjectName("IconBtn")
        sync_btn.setToolTip("Sync channel manifest")
        sync_btn.clicked.connect(self._sync_channel)
        topbar.addWidget(sync_btn)

        clear_btn = QtWidgets.QPushButton("Clear Cache")
        clear_btn.setObjectName("IconBtn")
        clear_btn.clicked.connect(self._clear_cache)
        topbar.addWidget(clear_btn)

        guide_btn = QtWidgets.QPushButton("Guide")
        guide_btn.setObjectName("IconBtn")
        guide_btn.clicked.connect(self._open_tutorial)
        topbar.addWidget(guide_btn)

        settings_btn = QtWidgets.QPushButton("Settings")
        settings_btn.setObjectName("IconBtn")
        settings_btn.clicked.connect(self._open_settings)
        topbar.addWidget(settings_btn)

        mbox.addLayout(topbar)

        head_row = QtWidgets.QHBoxLayout()
        head_row.setSpacing(10)
        self.page_title = QtWidgets.QLabel("My vault")
        self.page_title.setStyleSheet("font-size: 24px; font-weight: 700; color: #0f172a; letter-spacing: -0.4px;")
        head_row.addWidget(self.page_title)

        self.up_btn = QtWidgets.QPushButton("Up")
        self.up_btn.setObjectName("IconBtn")
        self.up_btn.clicked.connect(self._go_up)
        self.up_btn.hide()
        head_row.addWidget(self.up_btn)

        self.crumb_layout = QtWidgets.QHBoxLayout()
        self.crumb_layout.setContentsMargins(6, 0, 0, 0)
        self.crumb_layout.setSpacing(2)
        head_row.addLayout(self.crumb_layout, 1)

        new_dir_btn = QtWidgets.QPushButton("+ New folder")
        new_dir_btn.setObjectName("IconBtn")
        new_dir_btn.clicked.connect(self._new_folder)
        head_row.addWidget(new_dir_btn)

        up_folder_btn = QtWidgets.QPushButton("Upload folder")
        up_folder_btn.setObjectName("IconBtn")
        up_folder_btn.clicked.connect(self._upload_folder_dialog)
        head_row.addWidget(up_folder_btn)
        mbox.addLayout(head_row)

        self.pages = QtWidgets.QStackedWidget()

        vault_page = QtWidgets.QWidget()
        vlay = QtWidgets.QVBoxLayout(vault_page)
        vlay.setContentsMargins(0, 0, 0, 0)
        vlay.setSpacing(14)

        self.hero_banner = _HeroBannerWidget()
        vlay.addWidget(self.hero_banner)

        self.transfer_strip = QtWidgets.QWidget()
        self.transfer_strip.setObjectName("TransferStrip")
        self.transfer_strip.hide()
        tbox = QtWidgets.QVBoxLayout(self.transfer_strip)
        tbox.setContentsMargins(14, 10, 14, 10)
        tbox.setSpacing(6)
        self.transfer_lbl = QtWidgets.QLabel("")
        self.transfer_lbl.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #1e40af;")
        self.transfer_bar = QtWidgets.QProgressBar()
        self.transfer_bar.setRange(0, 100)
        tbox.addWidget(self.transfer_lbl)
        tbox.addWidget(self.transfer_bar)
        vlay.addWidget(self.transfer_strip)

        self.folders_section = QtWidgets.QWidget()
        flay = QtWidgets.QVBoxLayout(self.folders_section)
        flay.setContentsMargins(0, 2, 0, 2)
        flay.setSpacing(10)
        fhead = QtWidgets.QHBoxLayout()
        flabel = QtWidgets.QLabel("Folders")
        flabel.setStyleSheet("font-size: 15px; font-weight: 700; color: #0f172a;")
        fhead.addWidget(flabel)
        fhead.addStretch()
        flay.addLayout(fhead)

        self.folders_row = QtWidgets.QHBoxLayout()
        self.folders_row.setSpacing(12)
        flay.addLayout(self.folders_row)
        vlay.addWidget(self.folders_section)

        files_head = QtWidgets.QHBoxLayout()
        self.files_heading = QtWidgets.QLabel("Files")
        self.files_heading.setStyleSheet("font-size: 15px; font-weight: 700; color: #0f172a;")
        files_head.addWidget(self.files_heading)
        files_head.addStretch()
        view_all_btn = QtWidgets.QPushButton("Recent >")
        view_all_btn.setObjectName("LinkBtn")
        view_all_btn.clicked.connect(lambda: self._switch_view("recent"))
        files_head.addWidget(view_all_btn)
        vlay.addLayout(files_head)

        self.table = _FileDropTable(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Name", "ID / Hash", "Size", "Modified", "Status", "Telegram"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.cellDoubleClicked.connect(self._on_double_click)
        self.table.pathsDropped.connect(self._handle_dropped_paths)

        hdr = self.table.horizontalHeader()
        hdr.setMinimumSectionSize(56)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        vlay.addWidget(self.table, 1)

        self.pages.addWidget(vault_page)

        transfers_page = QtWidgets.QWidget()
        tr_lay = QtWidgets.QVBoxLayout(transfers_page)
        tr_lay.setContentsMargins(0, 0, 0, 0)
        tr_lay.setSpacing(10)
        self.transfers_summary = QtWidgets.QLabel("No active transfers right now.")
        self.transfers_summary.setStyleSheet("color: #64748b; font-size: 13px;")
        tr_lay.addWidget(self.transfers_summary)
        self.transfers_table = QtWidgets.QTableWidget(0, 4)
        self.transfers_table.setHorizontalHeaderLabels(["File", "Direction", "Progress", "Speed"])
        self.transfers_table.verticalHeader().setVisible(False)
        self.transfers_table.setShowGrid(False)
        self.transfers_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.transfers_table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3):
            self.transfers_table.horizontalHeader().setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        tr_lay.addWidget(self.transfers_table, 1)
        self.pages.addWidget(transfers_page)

        logs_page = QtWidgets.QWidget()
        l_lay = QtWidgets.QVBoxLayout(logs_page)
        l_lay.setContentsMargins(0, 0, 0, 0)
        l_lay.setSpacing(10)
        self.log_box = QtWidgets.QPlainTextEdit()
        self.log_box.setReadOnly(True)
        l_top = QtWidgets.QHBoxLayout()
        l_sub = QtWidgets.QLabel("Live background engine & mount log")
        l_sub.setStyleSheet("color: #64748b; font-size: 13px;")
        copy_logs_btn = QtWidgets.QPushButton("Copy Logs")
        copy_logs_btn.setObjectName("IconBtn")
        copy_logs_btn.clicked.connect(
            lambda: QtWidgets.QApplication.clipboard().setText(self.log_box.toPlainText())
        )
        clear_logs_btn = QtWidgets.QPushButton("Clear")
        clear_logs_btn.setObjectName("IconBtn")
        clear_logs_btn.clicked.connect(self.log_box.clear)
        l_top.addWidget(l_sub)
        l_top.addStretch()
        l_top.addWidget(copy_logs_btn)
        l_top.addWidget(clear_logs_btn)
        l_lay.addLayout(l_top)
        l_lay.addWidget(self.log_box, 1)
        self.pages.addWidget(logs_page)

        mbox.addWidget(self.pages, 1)

        self.footer_stats = QtWidgets.QLabel("0 files · 0 B")
        self.footer_stats.setStyleSheet("color: #64748b; font-size: 11.5px;")
        mbox.addWidget(self.footer_stats)

        shell.addWidget(main_col, 1)
        self.setCentralWidget(central)

    def _sync_nav_icons(self) -> None:
        self.nav_vault_btn.setIcon(_nav_icon("vault", self.nav_vault_btn.isChecked()))
        self.nav_recent_btn.setIcon(_nav_icon("recent", self.nav_recent_btn.isChecked()))
        self.nav_transfers_btn.setIcon(_nav_icon("transfers", self.nav_transfers_btn.isChecked()))
        self.nav_logs_btn.setIcon(_nav_icon("logs", self.nav_logs_btn.isChecked()))

    def _switch_view(self, mode: str) -> None:
        self._view_mode = mode
        self.nav_vault_btn.setChecked(mode == "vault")
        self.nav_recent_btn.setChecked(mode == "recent")
        self.nav_transfers_btn.setChecked(mode == "transfers")
        self.nav_logs_btn.setChecked(mode == "logs")
        self._sync_nav_icons()

        if mode in ("vault", "recent"):
            self.pages.setCurrentIndex(0)
            self.page_title.setText("My vault" if mode == "vault" else "Recent files")
            self.hero_banner.setVisible(mode == "vault" and not self.search_edit.text().strip())
            self.files_heading.setText("Recent files" if mode == "recent" else "Files")
            self._load_directory(self._current_path)
        elif mode == "transfers":
            self.pages.setCurrentIndex(1)
            self.page_title.setText("Transfers")
        else:
            self.pages.setCurrentIndex(2)
            self.page_title.setText("Activity Logs")

    def _build_tray(self) -> None:
        self.tray = QtWidgets.QSystemTrayIcon(self._icon, self)
        self.tray.setToolTip(f"{APP_NAME} — Running in background")

        self.tray_menu = QtWidgets.QMenu(self)
        act_open = self.tray_menu.addAction(f"Open {APP_NAME}")
        act_open.triggered.connect(self.bring_to_front)

        self.tray_mount_act = self.tray_menu.addAction("Mount Drive")
        self.tray_mount_act.triggered.connect(self._toggle_mount)

        act_explorer = self.tray_menu.addAction("Open Drive in Explorer")
        act_explorer.triggered.connect(self._open_drive_in_explorer)

        act_sync = self.tray_menu.addAction("Sync from Channel")
        act_sync.triggered.connect(self._sync_channel)

        act_clear = self.tray_menu.addAction("Clear Temp Cache")
        act_clear.triggered.connect(self._clear_cache)

        act_guide = self.tray_menu.addAction("Tutorial / Setup Guide")
        act_guide.triggered.connect(self._open_tutorial)

        self.tray_menu.addSeparator()
        act_quit = self.tray_menu.addAction(f"Quit {APP_NAME}")
        act_quit.triggered.connect(self.quit_application)

        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _start_timers(self) -> None:
        self._poll_timer = QtCore.QTimer(self)
        self._poll_timer.setInterval(1200)
        self._poll_timer.timeout.connect(self._on_tick)
        self._poll_timer.start()

        self._search_timer = QtCore.QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(lambda: self._load_directory(self._current_path))

    def _run_async(self, fn, *, on_done=None, on_error=None) -> None:
        task = _Task(fn)
        self._active_tasks.add(task)

        def _cleanup_done(res) -> None:
            self._active_tasks.discard(task)
            if on_done:
                on_done(res)

        def _cleanup_err(msg: str) -> None:
            self._active_tasks.discard(task)
            if on_error:
                on_error(msg)
            else:
                self._append_status_note(msg)

        task.signals.done.connect(_cleanup_done)
        task.signals.error.connect(_cleanup_err)
        self._pool.start(task)

    def _append_status_note(self, text: str) -> None:
        self.controller.log(text)
        self._refresh_logs()

    def bring_to_front(self) -> None:
        self.setWindowState(self.windowState() & ~QtCore.Qt.WindowState.WindowMinimized)
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def hide_to_tray(self) -> None:
        self.hide()
        if not self._tray_notified_once:
            self._tray_notified_once = True
            self.tray.showMessage(
                APP_NAME,
                "Running in system tray. Click the tray icon to reopen.",
                QtWidgets.QSystemTrayIcon.MessageIcon.Information,
                2500,
            )

    def changeEvent(self, event: QtCore.QEvent) -> None:
        if event.type() == QtCore.QEvent.Type.WindowStateChange and self.isMinimized():
            QtCore.QTimer.singleShot(0, self.hide_to_tray)
        super().changeEvent(event)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self._force_quit:
            event.accept()
            return
        event.ignore()
        self.hide_to_tray()

    def quit_application(self) -> None:
        self._force_quit = True
        self._poll_timer.stop()
        self.tray.hide()
        self.controller.shutdown()
        QtWidgets.QApplication.quit()

    def _on_tray_activated(self, reason) -> None:
        if reason in (
            QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick,
            QtWidgets.QSystemTrayIcon.ActivationReason.Trigger,
        ):
            self.bring_to_front()

    def _on_tick(self) -> None:
        if self._force_quit or self.controller._closed:
            return
        s = self.controller.status_snapshot()
        had_pending = bool(s["active_transfers"] or s["stats"]["pending"] > 0)
        self._apply_status(s)
        self._refresh_logs()
        if had_pending:
            self._load_directory(self._current_path)

    def _refresh_status(self) -> None:
        if self._force_quit or self.controller._closed:
            return
        self._apply_status(self.controller.status_snapshot())

    def _apply_status(self, s: dict) -> None:
        title_str = s.get("channel_title") or APP_NAME
        self.channel_lbl.setText(title_str)
        initials = "".join(w[0].upper() for w in title_str.split()[:2]) or "TV"
        self.avatar_lbl.setText(initials)

        if s["telegram_connected"]:
            self.tg_dot.setStyleSheet("color: #16a34a; font-size: 11px;")
            self.tg_pill.setText("Telegram connected")
        elif s["telegram_error"]:
            self.tg_dot.setStyleSheet("color: #dc2626; font-size: 11px;")
            self.tg_pill.setText("Disconnected")
        else:
            self.tg_dot.setStyleSheet("color: #94a3b8; font-size: 11px;")
            self.tg_pill.setText("Not signed in")

        drive = s.get("mounted_drive") or s.get("drive_letter") or "T:"
        if s["mounted"]:
            self.mount_btn.setText("Unmount")
            self.tray_mount_act.setText(f"Unmount {drive}\\")
            self.open_drive_btn.setText(f"Open {drive}\\")
            self.open_drive_btn.setEnabled(True)
        else:
            self.mount_btn.setText(f"Mount {drive}\\")
            self.tray_mount_act.setText(f"Mount {drive}\\")
            self.open_drive_btn.setText(f"Open {drive}\\")
            self.open_drive_btn.setEnabled(False)

        active = s.get("active_transfers") or []
        self.nav_transfers_btn.setText(
            f"Transfers ({len(active)})" if active else "Transfers"
        )
        if active:
            total_sent = sum(t["sent"] for t in active)
            total_all = max(1, sum(t["total"] for t in active))
            total_bps = sum(t["speed_bps"] for t in active)
            pct = min(100, int((total_sent / total_all) * 100))
            names = ", ".join(Path(t["path"]).name for t in active[:2])
            if len(active) > 2:
                names += f" +{len(active) - 2}"
            self.transfer_lbl.setText(
                f"Uploading {len(active)} file(s): {names}  ·  {pct}%  ·  {_format_size(total_bps)}/s"
            )
            self.transfer_bar.setValue(pct)
            self.transfer_strip.show()
            self.transfers_summary.setText(f"{len(active)} active transfer(s) in progress")
        else:
            self.transfer_strip.hide()
            self.transfers_summary.setText("No active transfers right now.")

        self.transfers_table.setRowCount(len(active))
        for r, tr in enumerate(active):
            tot = max(1, tr["total"])
            pct = min(100, int((tr["sent"] / tot) * 100))
            self.transfers_table.setItem(r, 0, QtWidgets.QTableWidgetItem(Path(tr["path"]).name))
            self.transfers_table.setItem(r, 1, QtWidgets.QTableWidgetItem(str(tr.get("direction", "upload")).capitalize()))
            self.transfers_table.setItem(r, 2, QtWidgets.QTableWidgetItem(f"{pct}% ({_format_size(tr['sent'])} / {_format_size(tr['total'])})"))
            self.transfers_table.setItem(r, 3, QtWidgets.QTableWidgetItem(f"{_format_size(tr['speed_bps'])}/s"))

        st = s["stats"]
        mount_note = f"{drive}\\ mounted" if s["mounted"] else "Unmounted"
        self.hero_banner.set_summary(
            f"{_format_size(st['total_bytes'])} stored  ·  {st['files']:,} files  ·  {mount_note}"
        )

        cache_mode = "auto-clean" if s.get("auto_evict", True) else f"limit {s.get('cache_max_mb', 0)} MB"
        self.footer_stats.setText(
            f"{st['files']} files · {st['dirs']} folders · {_format_size(st['total_bytes'])} · "
            f"Cache: {_format_size(s['cache_used_bytes'])} ({cache_mode}) · "
            f"{s['upload_workers']}x workers · {s['crypto_backend']}"
        )

    def _refresh_logs(self) -> None:
        new_logs = self.controller.get_logs(since_id=self._last_log_id)
        if not new_logs:
            return
        for item in new_logs:
            self.log_box.appendPlainText(f"{item['ts']}  {item['message']}")
            self._last_log_id = item["id"]

    def _rebuild_breadcrumbs(self) -> None:
        while self.crumb_layout.count():
            child = self.crumb_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        parts = [p for p in self._current_path.split("/") if p]
        self.up_btn.setVisible(len(parts) > 0 and self._view_mode == "vault")
        if not parts or self._view_mode != "vault":
            self.crumb_layout.addStretch()
            return

        def _add(label: str, path: str, bold: bool = False) -> None:
            btn = QtWidgets.QPushButton(label)
            btn.setObjectName("CrumbBtn")
            if bold:
                btn.setStyleSheet("font-weight: 700; color: #0f172a;")
            btn.clicked.connect(lambda: self._navigate_to(path))
            self.crumb_layout.addWidget(btn)

        _add("Root", "/", bold=False)
        acc = ""
        for idx, part in enumerate(parts):
            sep = QtWidgets.QLabel("/")
            sep.setStyleSheet("color: #94a3b8;")
            self.crumb_layout.addWidget(sep)
            acc += f"/{part}"
            _add(part, acc, bold=(idx == len(parts) - 1))
        self.crumb_layout.addStretch()

    def _go_up(self) -> None:
        if self._current_path == "/":
            return
        parent = self._current_path.rsplit("/", 1)[0] or "/"
        self._navigate_to(parent)

    def _navigate_to(self, path: str) -> None:
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self._view_mode = "vault"
        self.nav_vault_btn.setChecked(True)
        self.nav_recent_btn.setChecked(False)
        self.nav_transfers_btn.setChecked(False)
        self.nav_logs_btn.setChecked(False)
        self._sync_nav_icons()
        self.pages.setCurrentIndex(0)
        self.page_title.setText("My vault")
        self._load_directory(path)

    def _on_search_changed(self) -> None:
        if self._view_mode not in ("vault", "recent"):
            self._switch_view("vault")
        self._search_timer.start()

    def _rebuild_folder_cards(self, folders: list[FileEntry]) -> None:
        while self.folders_row.count():
            child = self.folders_row.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        show_cards = bool(folders) and self._view_mode == "vault" and not self.search_edit.text().strip()
        self.folders_section.setVisible(show_cards)
        if not show_cards:
            return

        for idx, folder in enumerate(folders[:4]):
            try:
                cnt = self.controller.index.count_descendant_files(folder.path)
            except Exception:
                cnt = 0
            card = _FolderCard(folder, cnt, idx)
            card.clicked.connect(lambda f: self._navigate_to(f.path))
            card.menuRequested.connect(self._open_entry_menu)
            self.folders_row.addWidget(card, 1)
        if len(folders) < 4:
            self.folders_row.addStretch(max(1, 4 - len(folders)))

    def _load_directory(self, path: str) -> None:
        if self._force_quit or self.controller._closed:
            return
        self._current_path = normalize_path(path)
        self._rebuild_breadcrumbs()
        q = self.search_edit.text().strip()
        self.hero_banner.setVisible(self._view_mode == "vault" and not q)
        try:
            if q:
                entries: list[FileEntry] = self.controller.index.search(q)
            elif self._view_mode == "recent":
                entries = self.controller.index.list_recent(limit=50)
            else:
                entries = self.controller.index.list_dir(self._current_path)
        except Exception:
            entries = []

        folders = [e for e in entries if e.is_dir]
        self._rebuild_folder_cards(folders)

        if q:
            self.files_heading.setText(f"Search results ({len(entries)})")
        elif self._view_mode == "recent":
            self.files_heading.setText("Recent files")
        else:
            self.files_heading.setText("Files")

        muted = QtGui.QColor("#64748b")
        mono_font = QtGui.QFont("Consolas", 9.5)

        self.table.setRowCount(len(entries))
        for row, item in enumerate(entries):
            name_text = item.path if (q or self._view_mode == "recent") else item.name
            cat = _entry_category(item.name, item.is_dir)
            name_item = QtWidgets.QTableWidgetItem(_file_badge_icon(cat), name_text)
            name_item.setData(QtCore.Qt.ItemDataRole.UserRole, item)

            hash_part = f" · {item.short_hash}" if item.short_hash else ""
            id_item = QtWidgets.QTableWidgetItem(f"{item.uid}{hash_part}")
            id_item.setFont(mono_font)
            id_item.setForeground(muted)

            size_item = QtWidgets.QTableWidgetItem("—" if item.is_dir else _format_size(item.size))
            size_item.setForeground(muted)

            date_item = QtWidgets.QTableWidgetItem(_format_filetime(item.mtime))
            date_item.setForeground(muted)

            status_txt = "Folder" if item.is_dir else item.sync_state.capitalize()
            status_item = QtWidgets.QTableWidgetItem(status_txt)
            if item.is_dir:
                status_item.setForeground(QtGui.QColor("#2563eb"))
            elif item.sync_state == "synced":
                status_item.setForeground(QtGui.QColor("#16a34a"))
            elif item.sync_state == "error":
                status_item.setForeground(QtGui.QColor("#dc2626"))
            else:
                status_item.setForeground(QtGui.QColor("#d97706"))

            if item.is_dir:
                tg_text = "—"
            elif item.msg_ids:
                tag = " · zip" if item.archive_format == "zip" else (" · folder zip" if item.archive_format == "bundle_zip" else "")
                tg_text = ", ".join(f"#{m}" for m in item.msg_ids) + tag
            else:
                tg_text = "—"
            tg_item = QtWidgets.QTableWidgetItem(tg_text)
            tg_item.setFont(mono_font)
            tg_item.setForeground(muted)

            for col, cell in enumerate((name_item, id_item, size_item, date_item, status_item, tg_item)):
                self.table.setItem(row, col, cell)

    def _selected_entry(self) -> FileEntry | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        cell = self.table.item(row, 0)
        return cell.data(QtCore.Qt.ItemDataRole.UserRole) if cell else None

    def _on_double_click(self, row: int, _col: int) -> None:
        cell = self.table.item(row, 0)
        if not cell:
            return
        entry: FileEntry = cell.data(QtCore.Qt.ItemDataRole.UserRole)
        if entry.is_dir:
            self._navigate_to(entry.path)
        else:
            self._open_entry_locally(entry)

    def _open_entry_locally(self, entry: FileEntry) -> None:
        self._append_status_note(f"Opening {entry.name}...")

        def _job():
            _, local = self.controller.prepare_download(entry.path)
            s = self.controller.status_snapshot()
            if s["mounted"]:
                win_target = Path(f"{s['mounted_drive']}\\{entry.path.lstrip('/').replace('/', '\\')}")
                if win_target.exists():
                    return str(win_target)
            return str(local)

        self._run_async(
            _job,
            on_done=lambda p: os.startfile(p),
            on_error=lambda err: QtWidgets.QMessageBox.warning(self, "Open Failed", err),
        )

    def _download_entry_as(self, entry: FileEntry) -> None:
        dest, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save File As", entry.name)
        if not dest:
            return

        def _job():
            _, local = self.controller.prepare_download(entry.path)
            shutil.copyfile(local, dest)
            self.controller.evict_entry(entry.id)
            return dest

        self._run_async(
            _job,
            on_done=lambda p: self._append_status_note(f"Saved {entry.name} -> {p}"),
            on_error=lambda err: QtWidgets.QMessageBox.warning(self, "Download Failed", err),
        )

    def _open_entry_menu(self, entry: FileEntry, global_pos: QtCore.QPoint) -> None:
        menu = QtWidgets.QMenu(self)
        if entry.is_dir:
            menu.addAction("Open Folder", lambda: self._navigate_to(entry.path))
            menu.addAction("Pack Folder as TG Zip", lambda: self._pack_folder(entry))
        else:
            menu.addAction("Open", lambda: self._open_entry_locally(entry))
            menu.addAction("Save As...", lambda: self._download_entry_as(entry))
            if entry.sync_state in ("error", "pending"):
                menu.addAction("Retry Upload", lambda: self._retry_entry(entry))
        menu.addSeparator()
        menu.addAction("Copy TG-ID", lambda: QtWidgets.QApplication.clipboard().setText(entry.uid))
        if entry.sha256:
            menu.addAction("Copy SHA-256", lambda: QtWidgets.QApplication.clipboard().setText(entry.sha256))
        menu.addSeparator()
        menu.addAction("Rename / Move", lambda: self._rename_entry(entry))
        menu.addAction("Delete", lambda: self._delete_entry(entry))
        menu.exec(global_pos)

    def _show_context_menu(self, pos: QtCore.QPoint) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        self._open_entry_menu(entry, self.table.viewport().mapToGlobal(pos))

    def _toggle_mount(self) -> None:
        s = self.controller.status_snapshot()
        if s["mounted"]:
            self.mount_btn.setEnabled(False)
            self._run_async(
                self.controller.unmount,
                on_done=lambda _: (self.mount_btn.setEnabled(True), self._refresh_status()),
                on_error=lambda e: (self.mount_btn.setEnabled(True), QtWidgets.QMessageBox.warning(self, "Unmount Failed", e)),
            )
            return

        if not self.controller.is_telegram_configured():
            wiz = SetupWizard(self.controller.store, self)
            if wiz.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                return

        self.mount_btn.setEnabled(False)
        self._run_async(
            self.controller.mount,
            on_done=lambda _: (self.mount_btn.setEnabled(True), self._refresh_status()),
            on_error=lambda e: (self.mount_btn.setEnabled(True), QtWidgets.QMessageBox.warning(self, "Mount Failed", e)),
        )

    def _open_drive_in_explorer(self) -> None:
        s = self.controller.status_snapshot()
        if s["mounted"] and s["mounted_drive"]:
            os.startfile(f"{s['mounted_drive']}\\")

    def _new_folder(self) -> None:
        name, ok = QtWidgets.QInputDialog.getText(
            self, "New Folder", f"Folder name in {self._current_path}:"
        )
        if not ok or not name.strip():
            return
        clean = name.strip().strip("\\/")
        target = f"/{clean}" if self._current_path == "/" else f"{self._current_path}/{clean}"
        try:
            self.controller.index.create_entry(target, is_dir=True)
            if self.controller.tg is not None:
                self.controller.tg.mark_manifest_dirty()
            self._load_directory(self._current_path)
            self._refresh_status()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "New Folder Failed", str(exc))

    def _upload_files_dialog(self) -> None:
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Select Files to Upload")
        if paths:
            self._handle_dropped_paths([Path(p) for p in paths])

    def _upload_folder_dialog(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Select Folder (Packed as TG Zip)")
        if folder:
            self._handle_dropped_paths([Path(folder)])

    def _handle_dropped_paths(self, paths: list[Path]) -> None:
        target_dir = self._current_path

        def _job():
            for p in paths:
                if p.is_dir():
                    folder_target = f"/{p.name}" if target_dir == "/" else f"{target_dir}/{p.name}"
                    if self.controller.tg is not None:
                        pairs = [
                            (sub.relative_to(p).as_posix(), sub)
                            for sub in sorted(p.rglob("*"))
                            if sub.is_file()
                        ]
                        self.controller.tg.upload_folder_bundle(folder_target, pairs)
                    else:
                        for sub in sorted(p.rglob("*")):
                            if sub.is_file():
                                rel = sub.relative_to(p).as_posix()
                                sub_parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
                                dest_dir = (
                                    folder_target
                                    if not sub_parent
                                    else f"{folder_target}/{sub_parent}"
                                )
                                with open(sub, "rb") as fp:
                                    self.controller.save_uploaded_file(dest_dir, sub.name, fp)
                elif p.is_file():
                    with open(p, "rb") as fp:
                        self.controller.save_uploaded_file(target_dir, p.name, fp)
            return len(paths)

        self._run_async(
            _job,
            on_done=lambda _: (self._load_directory(self._current_path), self._refresh_status()),
            on_error=lambda err: QtWidgets.QMessageBox.warning(self, "Upload Failed", err),
        )

    def _pack_folder(self, entry: FileEntry) -> None:
        self._run_async(
            lambda: self.controller.pack_existing_folder(entry.path),
            on_done=lambda _: (self._load_directory(self._current_path), self._refresh_status()),
            on_error=lambda err: QtWidgets.QMessageBox.warning(self, "Pack Failed", err),
        )

    def _retry_entry(self, entry: FileEntry) -> None:
        self.controller.retry_upload(entry.id)
        self._load_directory(self._current_path)
        self._refresh_status()

    def _rename_entry(self, entry: FileEntry) -> None:
        new_path, ok = QtWidgets.QInputDialog.getText(
            self, "Rename / Move", "New path:", text=entry.path
        )
        if not ok or not new_path.strip():
            return
        try:
            updated, replaced_ids = self.controller.index.rename_entry(entry.path, new_path.strip())
            if self.controller.tg is not None:
                if replaced_ids:
                    to_del = self.controller.index.filter_unreferenced_msg_ids(replaced_ids)
                    if to_del:
                        self.controller.tg.enqueue_delete(to_del)
                self.controller.tg.mark_manifest_dirty()
            self._load_directory(self._current_path)
            self._refresh_status()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Rename Failed", str(exc))

    def _delete_entry(self, entry: FileEntry) -> None:
        reply = QtWidgets.QMessageBox.question(
            self,
            "Delete",
            f"Delete {entry.path} from the drive and Telegram channel?",
        )
        if reply != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self._run_async(
            lambda: self.controller.delete_path(entry.path, recursive=True),
            on_done=lambda _: (self._load_directory(self._current_path), self._refresh_status()),
            on_error=lambda err: QtWidgets.QMessageBox.warning(self, "Delete Failed", err),
        )

    def _sync_channel(self) -> None:
        self._run_async(
            self.controller.sync_channel,
            on_done=lambda n: (
                self._append_status_note(f"Synced {n} entry(s) from channel"),
                self._load_directory(self._current_path),
                self._refresh_status(),
            ),
            on_error=lambda err: QtWidgets.QMessageBox.warning(self, "Sync Failed", err),
        )

    def _clear_cache(self) -> None:
        res = self.controller.clear_synced_cache()
        self._append_status_note(
            f"Cleared {res['removed']} cached file(s) ({_format_size(res['freed_bytes'])})"
        )
        self._refresh_status()

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.controller, self)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self._refresh_status()

    def _open_tutorial(self) -> None:
        cfg = self.controller.store.load()
        TutorialDialog(cfg.normalized_drive(), self).exec()


def _signal_existing_instance() -> bool:
    sock = QtNetwork.QLocalSocket()
    sock.connectToServer(_INSTANCE_SOCKET_NAME)
    if sock.waitForConnected(250):
        sock.write(b"SHOW")
        sock.flush()
        sock.waitForBytesWritten(250)
        sock.disconnectFromServer()
        return True
    return False


def run_desktop_app(
    *,
    auto_mount: bool = True,
    start_hidden: bool = False,
) -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(build_tray_icon())
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(_APP_QSS)

    if _signal_existing_instance():
        return 0

    store = ConfigStore()
    controller = DriveController(store)

    just_setup = False
    if not controller.is_telegram_configured():
        wiz = SetupWizard(store)
        if wiz.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            controller.shutdown()
            return 0
        just_setup = True

    win = TgDriveDesktopWindow(
        controller,
        auto_mount=auto_mount,
        start_hidden=start_hidden,
    )

    server = QtNetwork.QLocalServer(win)
    QtNetwork.QLocalServer.removeServer(_INSTANCE_SOCKET_NAME)
    server.listen(_INSTANCE_SOCKET_NAME)

    def _on_new_conn() -> None:
        conn = server.nextPendingConnection()
        if conn:
            conn.waitForReadyRead(200)
            conn.close()
            win.bring_to_front()

    server.newConnection.connect(_on_new_conn)

    if not start_hidden:
        win.show()

    cfg = store.load()
    if just_setup or not cfg.tutorial_seen:
        def _show_tutorial() -> None:
            TutorialDialog(cfg.normalized_drive(), win).exec()
            latest = store.load()
            latest.tutorial_seen = True
            store.save(latest)

        QtCore.QTimer.singleShot(450, _show_tutorial)

    try:
        return int(app.exec())
    finally:
        controller.shutdown()
