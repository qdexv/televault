from __future__ import annotations

import asyncio
import os
import subprocess
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from tgdrive.config import WINFSP_MSIL_DLL, ConfigStore
from tgdrive.telegram_backend import ensure_private_channel, is_valid_api_id

class SetupWizard(QtWidgets.QDialog):

    def __init__(self, store: ConfigStore, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("TeleVault — First-Time Setup")
        self.setMinimumSize(560, 470)

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._client = None
        self._logged_in = False

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(14)

        self.step_header = QtWidgets.QLabel()
        self.step_header.setStyleSheet("font-size: 15px; font-weight: 700; color: #111827;")
        root.addWidget(self.step_header)

        self.step_sub = QtWidgets.QLabel()
        self.step_sub.setStyleSheet("color: #6b7280; font-size: 12.5px;")
        self.step_sub.setWordWrap(True)
        root.addWidget(self.step_sub)

        self.stack = QtWidgets.QStackedWidget()
        root.addWidget(self.stack, 1)

        self._build_page_driver()
        self._build_page_api()
        self._build_page_login()
        self._build_page_preferences()

        nav = QtWidgets.QHBoxLayout()
        self.back_btn = QtWidgets.QPushButton("Back")
        self.next_btn = QtWidgets.QPushButton("Next")
        self.next_btn.setObjectName("PrimaryBtn")
        cancel_btn = QtWidgets.QPushButton("Cancel")

        nav.addWidget(cancel_btn)
        nav.addStretch()
        nav.addWidget(self.back_btn)
        nav.addWidget(self.next_btn)
        root.addLayout(nav)

        cancel_btn.clicked.connect(self.reject)
        self.back_btn.clicked.connect(self._go_back)
        self.next_btn.clicked.connect(self._go_next)

        self._set_step(0)

    def _build_page_driver(self) -> None:
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setSpacing(12)

        desc = QtWidgets.QLabel(
            "TeleVault turns a private Telegram channel into a real Windows drive (like T:\\) "
            "using the open-source WinFsp filesystem driver."
        )
        desc.setWordWrap(True)
        lay.addWidget(desc)

        self.driver_status_lbl = QtWidgets.QLabel()
        self.driver_status_lbl.setWordWrap(True)
        lay.addWidget(self.driver_status_lbl)

        btn_row = QtWidgets.QHBoxLayout()
        self.install_winfsp_btn = QtWidgets.QPushButton("Install WinFsp Automatically")
        self.install_winfsp_btn.setObjectName("PrimaryBtn")
        self.install_winfsp_btn.clicked.connect(self._install_winfsp)

        dl_btn = QtWidgets.QPushButton("Open winfsp.dev Download Page")
        dl_btn.clicked.connect(
            lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl("https://winfsp.dev/rel/"))
        )

        recheck_btn = QtWidgets.QPushButton("Re-check")
        recheck_btn.clicked.connect(self._refresh_driver_status)

        btn_row.addWidget(self.install_winfsp_btn)
        btn_row.addWidget(dl_btn)
        btn_row.addWidget(recheck_btn)
        btn_row.addStretch()
        lay.addLayout(btn_row)
        lay.addStretch()

        self.stack.addWidget(page)
        self._refresh_driver_status()

    def _refresh_driver_status(self) -> None:
        ok = WINFSP_MSIL_DLL.exists()
        if ok:
            self.driver_status_lbl.setText("Status: WinFsp driver detected and ready.")
            self.driver_status_lbl.setStyleSheet(
                "background:#dcfce7; color:#166534; padding:10px; border-radius:6px; font-weight:600;"
            )
            self.install_winfsp_btn.setEnabled(False)
        else:
            self.driver_status_lbl.setText(
                "Status: WinFsp is not installed yet. Click 'Install WinFsp Automatically' "
                "or download it from winfsp.dev, then click Re-check."
            )
            self.driver_status_lbl.setStyleSheet(
                "background:#fef3c7; color:#92400e; padding:10px; border-radius:6px;"
            )
            self.install_winfsp_btn.setEnabled(True)

    def _install_winfsp(self) -> None:
        self.install_winfsp_btn.setEnabled(False)
        self.driver_status_lbl.setText("Installing WinFsp via winget... Please approve any Windows prompt.")

        def _run():
            proc = subprocess.run(
                [
                    "winget",
                    "install",
                    "--id",
                    "WinFsp.WinFsp",
                    "-e",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                ],
                capture_output=True,
                text=True,
            )
            return proc.returncode

        def _done():
            self._refresh_driver_status()

        threading.Thread(
            target=lambda: (_run(), QtCore.QTimer.singleShot(0, _done)),
            daemon=True,
        ).start()

    def _build_page_api(self) -> None:
        cfg = self.store.load()
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setSpacing(10)

        guide_box = QtWidgets.QFrame()
        guide_box.setStyleSheet(
            "background:#ffffff; border:1px solid #e5e7eb; border-radius:8px; padding:10px;"
        )
        glay = QtWidgets.QVBoxLayout(guide_box)
        glay.setSpacing(6)

        link_row = QtWidgets.QHBoxLayout()
        guide_title = QtWidgets.QLabel("How to get your Telegram API ID & API Hash:")
        guide_title.setStyleSheet("font-weight:600;")
        open_tg_btn = QtWidgets.QPushButton("Open my.telegram.org")
        open_tg_btn.setObjectName("LinkBtn")
        open_tg_btn.clicked.connect(
            lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl("https://my.telegram.org"))
        )
        link_row.addWidget(guide_title)
        link_row.addWidget(open_tg_btn)
        link_row.addStretch()
        glay.addLayout(link_row)

        steps_lbl = QtWidgets.QLabel(
            "1. Click 'Open my.telegram.org' above and sign in with your phone number.\n"
            "2. Click 'API development tools' and create an app (any title & short name).\n"
            "3. Copy your numeric 'App api_id' and 32-character 'App api_hash' below."
        )
        steps_lbl.setWordWrap(True)
        steps_lbl.setStyleSheet("color:#4b5563; font-size:12.5px;")
        glay.addWidget(steps_lbl)
        lay.addWidget(guide_box)

        form = QtWidgets.QFormLayout()
        form.setSpacing(10)
        self.api_id_edit = QtWidgets.QLineEdit(
            str(cfg.api_id) if is_valid_api_id(cfg.api_id) else ""
        )
        self.api_id_edit.setPlaceholderText("e.g. 12345678 (digits only)")
        self.api_hash_edit = QtWidgets.QLineEdit(cfg.api_hash or "")
        self.api_hash_edit.setPlaceholderText("e.g. 32-character hex string")
        form.addRow("App api_id", self.api_id_edit)
        form.addRow("App api_hash", self.api_hash_edit)
        lay.addLayout(form)

        self.api_err_lbl = QtWidgets.QLabel("")
        self.api_err_lbl.setStyleSheet("color:#b91c1c;")
        self.api_err_lbl.setWordWrap(True)
        lay.addWidget(self.api_err_lbl)
        lay.addStretch()

        self.stack.addWidget(page)

    def _build_page_login(self) -> None:
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setSpacing(10)

        info = QtWidgets.QLabel(
            "Sign in with your Telegram account. TeleVault will automatically create (or reuse) "
            "a private Telegram channel to store your files."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color:#4b5563;")
        lay.addWidget(info)

        form = QtWidgets.QFormLayout()
        form.setSpacing(8)
        self.phone_edit = QtWidgets.QLineEdit()
        self.phone_edit.setPlaceholderText("+91... or +1...")
        self.code_edit = QtWidgets.QLineEdit()
        self.code_edit.setPlaceholderText("Code sent in Telegram app")
        self.code_edit.setEnabled(False)
        self.pw_edit = QtWidgets.QLineEdit()
        self.pw_edit.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.pw_edit.setPlaceholderText("Only if 2FA cloud password is enabled")
        self.pw_edit.setEnabled(False)

        form.addRow("Phone Number", self.phone_edit)
        form.addRow("Login Code", self.code_edit)
        form.addRow("2FA Password", self.pw_edit)
        lay.addLayout(form)

        btn_row = QtWidgets.QHBoxLayout()
        self.send_code_btn = QtWidgets.QPushButton("Send Telegram Code")
        self.send_code_btn.setObjectName("PrimaryBtn")
        self.verify_code_btn = QtWidgets.QPushButton("Verify & Connect Channel")
        self.verify_code_btn.setObjectName("PrimaryBtn")
        self.verify_code_btn.setEnabled(False)
        btn_row.addWidget(self.send_code_btn)
        btn_row.addWidget(self.verify_code_btn)
        btn_row.addStretch()
        lay.addLayout(btn_row)

        self.login_status_lbl = QtWidgets.QLabel("")
        self.login_status_lbl.setWordWrap(True)
        lay.addWidget(self.login_status_lbl)
        lay.addStretch()

        self.send_code_btn.clicked.connect(self._on_send_code)
        self.verify_code_btn.clicked.connect(self._on_sign_in)

        self.stack.addWidget(page)

    def _build_page_preferences(self) -> None:
        cfg = self.store.load()
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setSpacing(10)

        form = QtWidgets.QFormLayout()
        form.setSpacing(10)

        self.drive_combo = QtWidgets.QComboBox()
        for letter in ("T:", "U:", "V:", "W:", "X:", "Y:", "Z:"):
            self.drive_combo.addItem(letter)
        self.drive_combo.setCurrentText(cfg.normalized_drive())

        self.channel_edit = QtWidgets.QLineEdit(cfg.channel_title or "TeleVault")

        default_cache = cfg.cache_dir or (
            "D:\\TeleVaultCache" if Path("D:\\").exists() else str(self.store.default_cache_dir)
        )
        cache_row = QtWidgets.QHBoxLayout()
        self.cache_dir_edit = QtWidgets.QLineEdit(default_cache)
        browse_btn = QtWidgets.QPushButton("Browse")
        browse_btn.clicked.connect(self._browse_cache)
        cache_row.addWidget(self.cache_dir_edit, 1)
        cache_row.addWidget(browse_btn)

        self.auto_evict_cb = QtWidgets.QCheckBox(
            "Zero local cache (auto-delete temp files right after upload/read)"
        )
        self.auto_evict_cb.setChecked(bool(cfg.auto_evict))

        self.zip_files_cb = QtWidgets.QCheckBox(
            "Store files as .zip on Telegram (shows normally on PC)"
        )
        self.zip_files_cb.setChecked(bool(cfg.zip_files))

        form.addRow("Drive Letter", self.drive_combo)
        form.addRow("Channel Name", self.channel_edit)
        form.addRow("Temp Staging Folder", cache_row)
        form.addRow("", self.auto_evict_cb)
        form.addRow("", self.zip_files_cb)
        lay.addLayout(form)
        lay.addStretch()

        self.stack.addWidget(page)

    def _browse_cache(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Select Temp Staging Folder", self.cache_dir_edit.text()
        )
        if folder:
            self.cache_dir_edit.setText(folder)

    def _run_coro(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=60)

    def _set_step(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        titles = [
            ("Step 1 of 4 — Drive Driver Check", "Verify WinFsp is ready so TeleVault can mount as a Windows drive."),
            ("Step 2 of 4 — Telegram API Keys", "Connect using your personal Telegram API ID and API Hash."),
            ("Step 3 of 4 — Telegram Sign-In", "Authorize your account and connect your private storage channel."),
            ("Step 4 of 4 — Drive & Cache Settings", "Choose your drive letter, temp folder, and compression preferences."),
        ]
        self.step_header.setText(titles[idx][0])
        self.step_sub.setText(titles[idx][1])
        self.back_btn.setEnabled(idx > 0)
        self.next_btn.setText("Finish & Launch" if idx == 3 else "Next")

    def _go_back(self) -> None:
        cur = self.stack.currentIndex()
        if cur > 0:
            self._set_step(cur - 1)

    def _go_next(self) -> None:
        cur = self.stack.currentIndex()
        if cur == 0:
            self._set_step(1)
            return

        if cur == 1:
            raw_id = self.api_id_edit.text().strip()
            api_hash = self.api_hash_edit.text().strip()
            if not raw_id.isdigit() or not is_valid_api_id(int(raw_id)):
                self.api_err_lbl.setText(
                    "Invalid API ID. Enter the single positive integer from my.telegram.org."
                )
                return
            if len(api_hash) < 16:
                self.api_err_lbl.setText("Please enter your full API Hash from my.telegram.org.")
                return
            self.api_err_lbl.setText("")
            cfg = self.store.load()
            cfg.api_id = int(raw_id)
            cfg.api_hash = api_hash
            self.store.save(cfg)
            self._check_existing_session()
            self._set_step(2)
            return

        if cur == 2:
            if not self._logged_in:
                self.login_status_lbl.setStyleSheet("color:#b91c1c;")
                self.login_status_lbl.setText("Complete Telegram sign-in first before continuing.")
                return
            self._set_step(3)
            return

        if cur == 3:
            cfg = self.store.load()
            cfg.drive_letter = self.drive_combo.currentText()
            cfg.channel_title = self.channel_edit.text().strip() or "TeleVault"
            cache_dir = self.cache_dir_edit.text().strip()
            cfg.cache_dir = cache_dir or None
            cfg.auto_evict = self.auto_evict_cb.isChecked()
            cfg.zip_files = self.zip_files_cb.isChecked()
            self.store.save(cfg)
            self.store.set_cache_dir(cfg.cache_dir)
            self.accept()

    def _check_existing_session(self) -> None:
        if not self.store.session_path.with_suffix(".session").exists():
            return
        cfg = self.store.load()
        if not is_valid_api_id(cfg.api_id) or not cfg.api_hash:
            return

        async def _probe():
            from telethon import TelegramClient

            client = TelegramClient(str(self.store.session_path), int(cfg.api_id), cfg.api_hash)
            await client.connect()
            try:
                if await client.is_user_authorized():
                    _, updated = await ensure_private_channel(client, self.store, cfg)
                    return updated.channel_title, updated.channel_id
                return None
            finally:
                await client.disconnect()

        try:
            res = self._run_coro(_probe())
            if res is not None:
                title, cid = res
                self._logged_in = True
                self.login_status_lbl.setStyleSheet("color:#166534; font-weight:600;")
                self.login_status_lbl.setText(
                    f"Already signed in! Connected private channel '{title}' (#{cid}). Click Next."
                )
        except Exception:
            pass

    def _on_send_code(self) -> None:
        phone = self.phone_edit.text().strip()
        if not phone:
            self.login_status_lbl.setStyleSheet("color:#b91c1c;")
            self.login_status_lbl.setText("Enter your phone number with country code (e.g. +91...).")
            return
        cfg = self.store.load()
        self.send_code_btn.setEnabled(False)
        self.login_status_lbl.setStyleSheet("color:#4b5563;")
        self.login_status_lbl.setText("Sending login code via Telegram...")

        async def _send():
            from telethon import TelegramClient

            client = TelegramClient(str(self.store.session_path), int(cfg.api_id), str(cfg.api_hash))
            await client.connect()
            if await client.is_user_authorized():
                _, updated = await ensure_private_channel(client, self.store, cfg)
                await client.disconnect()
                return ("ALREADY", updated.channel_title, updated.channel_id)
            await client.send_code_request(phone)
            self._client = client
            return ("SENT", None, None)

        try:
            status, title, cid = self._run_coro(_send())
            if status == "ALREADY":
                self._logged_in = True
                self.login_status_lbl.setStyleSheet("color:#166534; font-weight:600;")
                self.login_status_lbl.setText(
                    f"Authorized! Connected private channel '{title}' (#{cid}). Click Next."
                )
                return
            self.code_edit.setEnabled(True)
            self.pw_edit.setEnabled(True)
            self.verify_code_btn.setEnabled(True)
            self.login_status_lbl.setText("Code sent. Check your Telegram app and enter it above.")
            self.code_edit.setFocus()
        except Exception as exc:
            self.send_code_btn.setEnabled(True)
            self.login_status_lbl.setStyleSheet("color:#b91c1c;")
            self.login_status_lbl.setText(str(exc))

    def _on_sign_in(self) -> None:
        if self._client is None:
            return
        phone = self.phone_edit.text().strip()
        code = self.code_edit.text().strip()
        pw = self.pw_edit.text()
        if not code:
            self.login_status_lbl.setStyleSheet("color:#b91c1c;")
            self.login_status_lbl.setText("Enter the Telegram code.")
            return

        async def _finish():
            from telethon.errors import SessionPasswordNeededError

            cfg = self.store.load()
            try:
                await self._client.sign_in(phone=phone, code=code)
            except SessionPasswordNeededError:
                if not pw:
                    raise RuntimeError("2FA password required. Enter it above and click Verify.")
                await self._client.sign_in(password=pw)
            _, updated = await ensure_private_channel(self._client, self.store, cfg)
            await self._client.disconnect()
            self._client = None
            return updated.channel_title, updated.channel_id

        try:
            title, cid = self._run_coro(_finish())
            self._logged_in = True
            self.verify_code_btn.setEnabled(False)
            self.login_status_lbl.setStyleSheet("color:#166534; font-weight:600;")
            self.login_status_lbl.setText(
                f"Signed in! Created/connected private channel '{title}' (#{cid}). Click Next."
            )
        except Exception as exc:
            self.login_status_lbl.setStyleSheet("color:#b91c1c;")
            self.login_status_lbl.setText(str(exc))

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self._client is not None:
            try:
                self._run_coro(self._client.disconnect())
            except Exception:
                pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        super().closeEvent(event)

class TutorialDialog(QtWidgets.QDialog):

    def __init__(self, drive_letter: str = "T:", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("TeleVault — Quick Setup & Usage Guide")
        self.setMinimumSize(540, 380)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        self.title_lbl = QtWidgets.QLabel()
        self.title_lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #111827;")
        root.addWidget(self.title_lbl)

        self.stack = QtWidgets.QStackedWidget()
        root.addWidget(self.stack, 1)

        dl = drive_letter.rstrip("\\/")
        slides = [
            (
                f"1. Use {dl}\\ Like Any Local Drive",
                f"TeleVault mounts your private Telegram channel as {dl}\\ in Windows Explorer "
                "(This PC -> Devices and drives).\n\n"
                "• Copy, paste, rename, or open files directly in Explorer.\n"
                "• Any desktop app (VS Code, Word, Photoshop, Python) can read and save directly to "
                f"{dl}\\.\n"
                "• Your private Telegram channel holds the actual files safely.",
            ),
            (
                "2. Fast Zip Compression & Folder Bundles",
                "• Single files are automatically packed as .zip on Telegram while appearing as normal "
                "files on your PC.\n"
                "• Drag and drop a whole folder into TeleVault (or click 'Upload Folder') to pack the "
                "entire folder into ONE .zip message on Telegram — while still browsing it as a normal "
                "folder on your PC.\n"
                "• Right-click any existing folder -> 'Pack Folder as TG Zip' to consolidate it anytime.",
            ),
            (
                "3. Zero Storage Waste & Instant Search",
                "• With 'Zero local cache' enabled, temporary staging files are automatically deleted "
                "the moment an upload or read completes, keeping your C: drive free.\n"
                "• Every file gets a unique ID (TG-000001) and SHA-256 hash.\n"
                "• Use the top search bar to find any file immediately by name, TG-ID, SHA-256 hash, "
                "or Telegram #msg ID.",
            ),
            (
                "4. Runs Quietly in the System Tray",
                "• Clicking Close (X), Minimize (_), or 'To Tray' hides TeleVault to the Windows System "
                "Tray near the clock (check the ^ arrow if hidden by Windows) while keeping "
                f"{dl}\\ mounted and uploads running.\n"
                "• Double-click the tray icon to reopen this window.\n"
                "• Right-click the tray icon and choose 'Quit TeleVault' when you want to unmount and exit.",
            ),
        ]

        for heading, body in slides:
            card = QtWidgets.QFrame()
            card.setStyleSheet(
                "background:#ffffff; border:1px solid #e5e7eb; border-radius:8px; padding:14px;"
            )
            clay = QtWidgets.QVBoxLayout(card)
            lbl = QtWidgets.QLabel(body)
            lbl.setWordWrap(True)
            lbl.setStyleSheet("font-size: 13.5px; line-height: 1.5; color: #1f2937;")
            clay.addWidget(lbl)
            clay.addStretch()
            self.stack.addWidget(card)

        self._slides = slides

        nav = QtWidgets.QHBoxLayout()
        self.page_ind = QtWidgets.QLabel("1 / 4")
        self.page_ind.setStyleSheet("color:#6b7280; font-size:12px;")
        self.prev_btn = QtWidgets.QPushButton("Back")
        self.next_btn = QtWidgets.QPushButton("Next")
        self.next_btn.setObjectName("PrimaryBtn")
        nav.addWidget(self.page_ind)
        nav.addStretch()
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.next_btn)
        root.addLayout(nav)

        self.prev_btn.clicked.connect(self._prev)
        self.next_btn.clicked.connect(self._next)
        self._show(0)

    def _show(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        self.title_lbl.setText(self._slides[idx][0])
        self.page_ind.setText(f"{idx + 1} / {len(self._slides)}")
        self.prev_btn.setEnabled(idx > 0)
        self.next_btn.setText("Done" if idx == len(self._slides) - 1 else "Next")

    def _prev(self) -> None:
        idx = self.stack.currentIndex()
        if idx > 0:
            self._show(idx - 1)

    def _next(self) -> None:
        idx = self.stack.currentIndex()
        if idx < len(self._slides) - 1:
            self._show(idx + 1)
        else:
            self.accept()
