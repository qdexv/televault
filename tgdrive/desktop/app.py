from __future__ import annotations

import asyncio
import os
import shutil
import sys
import threading
import time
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
QMainWindow, QDialog {
    background-color: #f6f7f9;
    color: #111827;
    font-family: "Segoe UI", -apple-system, sans-serif;
    font-size: 13px;
}
QWidget#HeaderBar {
    background-color: #ffffff;
    border-bottom: 1px solid #e5e7eb;
}
QWidget#FooterBar {
    background-color: #ffffff;
    border-top: 1px solid #e5e7eb;
}
QWidget#TransferStrip {
    background-color: #eff6ff;
    border-bottom: 1px solid #dbeafe;
}
QFrame#BreadcrumbBar {
    background-color: #f9fafb;
    border-bottom: 1px solid #e5e7eb;
}
QTableWidget {
    background-color: #ffffff;
    border: 1px solid #e5e7eb;
    border-radius: 8px;
    gridline-color: #f3f4f6;
    selection-background-color: #eff6ff;
    selection-color: #111827;
    outline: 0;
}
QTableWidget::item {
    padding: 6px 8px;
}
QHeaderView::section {
    background-color: #f9fafb;
    color: #6b7280;
    font-weight: 600;
    font-size: 12px;
    border: none;
    border-bottom: 1px solid #e5e7eb;
    padding: 7px 8px;
}
QLineEdit, QSpinBox, QComboBox {
    background-color: #ffffff;
    border: 1px solid #d1d5db;
    border-radius: 6px;
    padding: 6px 10px;
    color: #111827;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border-color: #2563eb;
}
QPushButton {
    background-color: #ffffff;
    border: 1px solid #d1d5db;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 500;
    color: #111827;
}
QPushButton:hover {
    background-color: #f3f4f6;
}
QPushButton:disabled {
    color: #9ca3af;
    background-color: #f9fafb;
}
QPushButton#PrimaryBtn {
    background-color: #2563eb;
    border-color: #2563eb;
    color: #ffffff;
}
QPushButton#PrimaryBtn:hover {
    background-color: #1d4ed8;
}
QPushButton#DangerBtn {
    background-color: #dc2626;
    border-color: #dc2626;
    color: #ffffff;
}
QPushButton#LinkBtn {
    background: transparent;
    border: none;
    color: #2563eb;
    padding: 2px 4px;
}
QPushButton#LinkBtn:hover {
    text-decoration: underline;
}
QLabel#StatusPillOk {
    background-color: #dcfce7;
    color: #166534;
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 11.5px;
    font-weight: 600;
}
QLabel#StatusPillNeutral {
    background-color: #f3f4f6;
    color: #4b5563;
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 11.5px;
    font-weight: 600;
}
QLabel#StatusPillErr {
    background-color: #fee2e2;
    color: #991b1b;
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 11.5px;
    font-weight: 600;
}
QPlainTextEdit {
    background-color: #ffffff;
    border: 1px solid #e5e7eb;
    border-radius: 6px;
    font-family: Consolas, "Courier New", monospace;
    font-size: 11.5px;
    color: #1f2937;
}
QProgressBar {
    border: none;
    background-color: #dbeafe;
    border-radius: 3px;
    height: 6px;
}
QProgressBar::chunk {
    background-color: #2563eb;
    border-radius: 3px;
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
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))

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
        p.setBrush(QtGui.QColor("#2563eb"))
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
        self.setWindowTitle("Sign in to TG Drive")
        self.setMinimumWidth(420)
        cfg = store.load()

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(10)

        hint = QtWidgets.QLabel(
            "Enter your Telegram API ID and API Hash from https://my.telegram.org."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #4b5563;")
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
        self.status_lbl.setStyleSheet("color: #4b5563;")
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
        self.setMinimumWidth(460)
        s = controller.status_snapshot()

        layout = QtWidgets.QVBoxLayout(self)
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
        info.setStyleSheet("color: #6b7280; font-size: 11.5px; margin-top: 6px;")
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
        self._last_log_id = 0
        self._tray_notified_once = False
        self._force_quit = False
        self._pool = QtCore.QThreadPool.globalInstance()
        self._active_tasks: set[_Task] = set()

        self.setWindowTitle(APP_NAME)
        self.resize(1040, 680)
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
        root = QtWidgets.QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QtWidgets.QWidget()
        header.setObjectName("HeaderBar")
        hbox = QtWidgets.QHBoxLayout(header)
        hbox.setContentsMargins(16, 10, 16, 10)
        hbox.setSpacing(8)

        title = QtWidgets.QLabel(APP_NAME)
        title.setStyleSheet("font-size: 16px; font-weight: 700; letter-spacing: -0.2px;")
        hbox.addWidget(title)

        self.tg_pill = QtWidgets.QLabel("Connecting...")
        self.tg_pill.setObjectName("StatusPillNeutral")
        hbox.addWidget(self.tg_pill)

        self.mount_pill = QtWidgets.QLabel("Unmounted")
        self.mount_pill.setObjectName("StatusPillNeutral")
        hbox.addWidget(self.mount_pill)

        self.mount_btn = QtWidgets.QPushButton("Mount")
        self.mount_btn.clicked.connect(self._toggle_mount)
        hbox.addWidget(self.mount_btn)

        self.open_drive_btn = QtWidgets.QPushButton("Open T:\\")
        self.open_drive_btn.clicked.connect(self._open_drive_in_explorer)
        hbox.addWidget(self.open_drive_btn)

        hbox.addStretch()

        self.search_edit = QtWidgets.QLineEdit()
        self.search_edit.setPlaceholderText("Search name, TG-ID, SHA-256, #msg...")
        self.search_edit.setFixedWidth(250)
        self.search_edit.textChanged.connect(self._on_search_changed)
        hbox.addWidget(self.search_edit)

        new_dir_btn = QtWidgets.QPushButton("New Folder")
        new_dir_btn.clicked.connect(self._new_folder)
        hbox.addWidget(new_dir_btn)

        up_folder_btn = QtWidgets.QPushButton("Upload Folder")
        up_folder_btn.clicked.connect(self._upload_folder_dialog)
        hbox.addWidget(up_folder_btn)

        up_files_btn = QtWidgets.QPushButton("Upload Files")
        up_files_btn.setObjectName("PrimaryBtn")
        up_files_btn.clicked.connect(self._upload_files_dialog)
        hbox.addWidget(up_files_btn)

        settings_btn = QtWidgets.QPushButton("Settings")
        settings_btn.clicked.connect(self._open_settings)
        hbox.addWidget(settings_btn)

        guide_btn = QtWidgets.QPushButton("Guide")
        guide_btn.setToolTip("Open setup & usage tutorial")
        guide_btn.clicked.connect(self._open_tutorial)
        hbox.addWidget(guide_btn)

        tray_btn = QtWidgets.QPushButton("To Tray")
        tray_btn.setToolTip("Hide window to System Tray (keeps running in background)")
        tray_btn.clicked.connect(self.hide_to_tray)
        hbox.addWidget(tray_btn)

        root.addWidget(header)

        self.transfer_strip = QtWidgets.QWidget()
        self.transfer_strip.setObjectName("TransferStrip")
        self.transfer_strip.hide()
        tbox = QtWidgets.QVBoxLayout(self.transfer_strip)
        tbox.setContentsMargins(16, 8, 16, 8)
        tbox.setSpacing(4)
        self.transfer_lbl = QtWidgets.QLabel("")
        self.transfer_lbl.setStyleSheet("font-size: 12px; font-weight: 500; color: #1e40af;")
        self.transfer_bar = QtWidgets.QProgressBar()
        self.transfer_bar.setRange(0, 100)
        tbox.addWidget(self.transfer_lbl)
        tbox.addWidget(self.transfer_bar)
        root.addWidget(self.transfer_strip)

        crumb_frame = QtWidgets.QFrame()
        crumb_frame.setObjectName("BreadcrumbBar")
        self.crumb_layout = QtWidgets.QHBoxLayout(crumb_frame)
        self.crumb_layout.setContentsMargins(14, 6, 14, 6)
        self.crumb_layout.setSpacing(2)
        root.addWidget(crumb_frame)

        body = QtWidgets.QWidget()
        bbox = QtWidgets.QVBoxLayout(body)
        bbox.setContentsMargins(16, 12, 16, 12)
        bbox.setSpacing(10)

        self.table = _FileDropTable(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Name", "ID / Hash", "Size", "Modified", "Status", "Telegram"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.cellDoubleClicked.connect(self._on_double_click)
        self.table.pathsDropped.connect(self._handle_dropped_paths)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)

        bbox.addWidget(self.table, 1)

        self.log_box = QtWidgets.QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setFixedHeight(135)
        self.log_box.hide()
        bbox.addWidget(self.log_box)

        root.addWidget(body, 1)

        footer = QtWidgets.QWidget()
        footer.setObjectName("FooterBar")
        fbox = QtWidgets.QHBoxLayout(footer)
        fbox.setContentsMargins(16, 7, 16, 7)
        fbox.setSpacing(10)

        self.footer_stats = QtWidgets.QLabel("0 files · 0 B")
        self.footer_stats.setStyleSheet("color: #6b7280; font-size: 12px;")
        fbox.addWidget(self.footer_stats)
        fbox.addStretch()

        sync_btn = QtWidgets.QPushButton("Sync Channel")
        sync_btn.clicked.connect(self._sync_channel)
        fbox.addWidget(sync_btn)

        clear_btn = QtWidgets.QPushButton("Clear Cache")
        clear_btn.clicked.connect(self._clear_cache)
        fbox.addWidget(clear_btn)

        self.logs_toggle_btn = QtWidgets.QPushButton("Show Logs")
        self.logs_toggle_btn.clicked.connect(self._toggle_logs)
        fbox.addWidget(self.logs_toggle_btn)

        root.addWidget(footer)
        self.setCentralWidget(central)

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
        if s["telegram_connected"]:
            self.tg_pill.setObjectName("StatusPillOk")
            self.tg_pill.setText(f"Connected · {s['channel_title']}")
        elif s["telegram_error"]:
            self.tg_pill.setObjectName("StatusPillErr")
            self.tg_pill.setText("Disconnected")
        else:
            self.tg_pill.setObjectName("StatusPillNeutral")
            self.tg_pill.setText("Not signed in")
        self.tg_pill.style().unpolish(self.tg_pill)
        self.tg_pill.style().polish(self.tg_pill)

        drive = s.get("mounted_drive") or s.get("drive_letter") or "T:"
        if s["mounted"]:
            self.mount_pill.setObjectName("StatusPillOk")
            self.mount_pill.setText(f"{drive}\\ Mounted")
            self.mount_btn.setText("Unmount")
            self.tray_mount_act.setText(f"Unmount {drive}\\")
            self.open_drive_btn.setText(f"Open {drive}\\")
            self.open_drive_btn.setEnabled(True)
        else:
            self.mount_pill.setObjectName("StatusPillNeutral")
            self.mount_pill.setText("Unmounted")
            self.mount_btn.setText(f"Mount {drive}\\")
            self.tray_mount_act.setText(f"Mount {drive}\\")
            self.open_drive_btn.setText(f"Open {drive}\\")
            self.open_drive_btn.setEnabled(False)
        self.mount_pill.style().unpolish(self.mount_pill)
        self.mount_pill.style().polish(self.mount_pill)

        active = s.get("active_transfers") or []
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
        else:
            self.transfer_strip.hide()

        st = s["stats"]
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

        def _add(label: str, path: str, bold: bool = False) -> None:
            btn = QtWidgets.QPushButton(label)
            btn.setObjectName("LinkBtn")
            if bold:
                btn.setStyleSheet("font-weight: 700; color: #111827;")
            btn.clicked.connect(lambda: self._navigate_to(path))
            self.crumb_layout.addWidget(btn)

        parts = [p for p in self._current_path.split("/") if p]
        _add(APP_NAME, "/", bold=(len(parts) == 0 and not self.search_edit.text().strip()))
        acc = ""
        for idx, part in enumerate(parts):
            sep = QtWidgets.QLabel("/")
            sep.setStyleSheet("color: #9ca3af;")
            self.crumb_layout.addWidget(sep)
            acc += f"/{part}"
            _add(part, acc, bold=(idx == len(parts) - 1 and not self.search_edit.text().strip()))
        self.crumb_layout.addStretch()

    def _navigate_to(self, path: str) -> None:
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self._load_directory(path)

    def _on_search_changed(self) -> None:
        self._search_timer.start()

    def _load_directory(self, path: str) -> None:
        if self._force_quit or self.controller._closed:
            return
        self._current_path = normalize_path(path)
        self._rebuild_breadcrumbs()
        q = self.search_edit.text().strip()
        try:
            entries: list[FileEntry] = (
                self.controller.index.search(q)
                if q
                else self.controller.index.list_dir(self._current_path)
            )
        except Exception:
            entries = []

        style = self.style()
        dir_icon = style.standardIcon(QtWidgets.QStyle.StandardPixmap.SP_DirIcon)
        file_icon = style.standardIcon(QtWidgets.QStyle.StandardPixmap.SP_FileIcon)

        self.table.setRowCount(len(entries))
        for row, item in enumerate(entries):
            name_text = item.path if q else item.name
            name_item = QtWidgets.QTableWidgetItem(dir_icon if item.is_dir else file_icon, name_text)
            name_item.setData(QtCore.Qt.ItemDataRole.UserRole, item)

            hash_part = f" · {item.short_hash}" if item.short_hash else ""
            id_item = QtWidgets.QTableWidgetItem(f"{item.uid}{hash_part}")
            id_item.setForeground(QtGui.QColor("#4b5563"))

            size_item = QtWidgets.QTableWidgetItem("—" if item.is_dir else _format_size(item.size))
            date_item = QtWidgets.QTableWidgetItem(_format_filetime(item.mtime))
            status_item = QtWidgets.QTableWidgetItem("Folder" if item.is_dir else item.sync_state.capitalize())

            if item.is_dir:
                tg_text = "—"
            elif item.msg_ids:
                tag = " · zip" if item.archive_format == "zip" else (" · folder zip" if item.archive_format == "bundle_zip" else "")
                tg_text = ", ".join(f"#{m}" for m in item.msg_ids) + tag
            else:
                tg_text = "—"
            tg_item = QtWidgets.QTableWidgetItem(tg_text)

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

    def _show_context_menu(self, pos: QtCore.QPoint) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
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
        menu.exec(self.table.viewport().mapToGlobal(pos))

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

    def _toggle_logs(self) -> None:
        visible = not self.log_box.isVisible()
        self.log_box.setVisible(visible)
        self.logs_toggle_btn.setText("Hide Logs" if visible else "Show Logs")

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
