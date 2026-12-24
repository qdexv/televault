from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import winreg
import zipfile
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

APP_NAME = "TeleVault"
APP_VERSION = "0.2.0"
PAYLOAD_NAME = "televault_payload.zip"
WINFSP_DLL = Path(r"C:\Program Files (x86)\WinFsp\bin\winfsp-msil.dll")

_INSTALLER_QSS = """
QDialog {
    background-color: #f6f7f9;
    color: #111827;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
QLineEdit {
    background-color: #ffffff;
    border: 1px solid #d1d5db;
    border-radius: 6px;
    padding: 6px 10px;
}
QPushButton {
    background-color: #ffffff;
    border: 1px solid #d1d5db;
    border-radius: 6px;
    padding: 6px 14px;
    font-weight: 500;
}
QPushButton#PrimaryBtn {
    background-color: #2563eb;
    border-color: #2563eb;
    color: #ffffff;
}
QPushButton#PrimaryBtn:hover {
    background-color: #1d4ed8;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #93c5fd;
    border-color: #93c5fd;
    color: #ffffff;
}
QPlainTextEdit {
    background-color: #ffffff;
    border: 1px solid #d1d5db;
    border-radius: 6px;
    padding: 8px;
    font-size: 12px;
    color: #374151;
}
QProgressBar {
    border: 1px solid #e5e7eb;
    background-color: #ffffff;
    border-radius: 4px;
    height: 10px;
}
QProgressBar::chunk {
    background-color: #2563eb;
    border-radius: 3px;
}
"""

def _resource_path(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name

def _build_televault_icon() -> QtGui.QIcon:
    ico = _resource_path("televault.ico")
    if ico.exists():
        return QtGui.QIcon(str(ico))
    dev_ico = Path(__file__).resolve().parent.parent / "build_tools" / "televault.ico"
    if dev_ico.exists():
        return QtGui.QIcon(str(dev_ico))
    icon = QtGui.QIcon()
    for size in (16, 24, 32, 48, 64):
        pm = QtGui.QPixmap(size, size)
        pm.fill(QtCore.Qt.GlobalColor.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.scale(size / 64.0, size / 64.0)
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

def _create_shortcut(lnk_path: Path, target_exe: Path, working_dir: Path, icon_path: Path) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps_cmd = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
        "$s.TargetPath='{tgt}';"
        "$s.WorkingDirectory='{wd}';"
        "$s.IconLocation='{ico}';"
        "$s.Save()"
    ).format(
        lnk=str(lnk_path).replace("'", "''"),
        tgt=str(target_exe).replace("'", "''"),
        wd=str(working_dir).replace("'", "''"),
        ico=str(icon_path).replace("'", "''"),
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )

def _register_uninstall(install_dir: Path, exe_path: Path) -> None:
    uninstall_bat = install_dir / "uninstall_televault.bat"
    uninstall_bat.write_text(
        "@echo off\r\n"
        "taskkill /F /IM TeleVault.exe >nul 2>&1\r\n"
        "reg delete \"HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\TeleVault\" /f >nul 2>&1\r\n"
        "reg delete \"HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run\" /v TeleVault /f >nul 2>&1\r\n"
        "del \"%USERPROFILE%\\Desktop\\TeleVault.lnk\" >nul 2>&1\r\n"
        "del \"%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\TeleVault.lnk\" >nul 2>&1\r\n"
        f"start /b cmd /c \"timeout /t 2 >nul & rmdir /s /q \\\"{install_dir}\\\"\"\r\n",
        encoding="utf-8",
    )
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\TeleVault"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as k:
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
        winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, "TeleVault")
        winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
        winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, str(exe_path))
        winreg.SetValueEx(
            k, "UninstallString", 0, winreg.REG_SZ, f'"{uninstall_bat}"'
        )
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)

def _set_autostart(enabled: bool, exe_path: Path) -> None:
    run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, run_key) as k:
        if enabled:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, f'"{exe_path}" --hidden')
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass

class InstallerDialog(QtWidgets.QDialog):
    progressSignal = QtCore.Signal(int, str)
    finishedSignal = QtCore.Signal(bool, str)

    _EULA_TEXT = (
        "TELEVAULT SOFTWARE LICENSE & USAGE AGREEMENT\n"
        "Version 0.2.0\n"
        "============================================================\n\n"
        "1. LOCAL SOFTWARE & PRIVACY\n"
        "TeleVault runs locally on your Windows computer. It does not send your files, "
        "API credentials, or usage telemetry to any developer or third-party server. "
        "Your Telegram API ID, API Hash, and session file remain stored strictly on your "
        "local machine (%LocalAppData%\\TeleVault).\n\n"
        "2. TELEGRAM CONNECTION & PRIVATE STORAGE\n"
        "TeleVault connects directly to official Telegram MTProto servers using the "
        "credentials you provide and stores uploaded files inside a private Telegram "
        "channel owned by your account. Use of Telegram's network is subject to Telegram's "
        "Terms of Service and file size limits.\n\n"
        "3. STAGING CACHE & BACKUP RESPONSIBILITY\n"
        "When zero-cache auto-clean is enabled, temporary staging files are removed from "
        "your local disk once transfers complete. You remain solely responsible for "
        "maintaining backups of critical or irreplaceable data.\n\n"
        "4. DISCLAIMER OF WARRANTY\n"
        "This software is provided 'AS IS', without warranty of any kind, express or "
        "implied. By clicking 'I accept the agreement' and continuing installation, you "
        "acknowledge and agree to these terms."
    )

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} Setup")
        self.setFixedSize(560, 440)
        self._icon = _build_televault_icon()
        self.setWindowIcon(self._icon)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(12)

        head_row = QtWidgets.QHBoxLayout()
        head_row.setSpacing(12)
        logo_lbl = QtWidgets.QLabel()
        logo_lbl.setPixmap(self._icon.pixmap(40, 40))
        logo_lbl.setFixedSize(40, 40)
        head_row.addWidget(logo_lbl)

        head_text = QtWidgets.QVBoxLayout()
        head_text.setSpacing(2)
        self.header = QtWidgets.QLabel(f"Install {APP_NAME} {APP_VERSION}")
        self.header.setStyleSheet("font-size: 17px; font-weight: 700;")
        self.sub = QtWidgets.QLabel(
            "Please review the License Agreement before continuing."
        )
        self.sub.setWordWrap(True)
        self.sub.setStyleSheet("color: #4b5563;")
        head_text.addWidget(self.header)
        head_text.addWidget(self.sub)
        head_row.addLayout(head_text, 1)
        root.addLayout(head_row)

        self.stack = QtWidgets.QStackedWidget()
        root.addWidget(self.stack, 1)

        p_eula = QtWidgets.QWidget()
        l_eula = QtWidgets.QVBoxLayout(p_eula)
        l_eula.setSpacing(8)
        eula_box = QtWidgets.QPlainTextEdit(self._EULA_TEXT)
        eula_box.setReadOnly(True)
        l_eula.addWidget(eula_box, 1)
        self.accept_radio = QtWidgets.QRadioButton("I accept the agreement")
        self.decline_radio = QtWidgets.QRadioButton("I do not accept the agreement")
        self.decline_radio.setChecked(True)
        l_eula.addWidget(self.accept_radio)
        l_eula.addWidget(self.decline_radio)
        self.stack.addWidget(p_eula)

        p0 = QtWidgets.QWidget()
        l0 = QtWidgets.QVBoxLayout(p0)
        l0.setSpacing(10)

        default_dir = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / APP_NAME
        dir_row = QtWidgets.QHBoxLayout()
        self.dir_edit = QtWidgets.QLineEdit(str(default_dir))
        browse_btn = QtWidgets.QPushButton("Browse")
        browse_btn.clicked.connect(self._browse)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse_btn)
        l0.addWidget(QtWidgets.QLabel("Install Folder:"))
        l0.addLayout(dir_row)

        self.desktop_cb = QtWidgets.QCheckBox("Create Desktop shortcut")
        self.desktop_cb.setChecked(True)
        self.startmenu_cb = QtWidgets.QCheckBox("Create Start Menu shortcut")
        self.startmenu_cb.setChecked(True)
        self.autostart_cb = QtWidgets.QCheckBox("Start TeleVault in system tray when Windows starts")
        self.autostart_cb.setChecked(False)
        self.winfsp_cb = QtWidgets.QCheckBox("Install WinFsp filesystem driver if not present")
        self.winfsp_cb.setChecked(not WINFSP_DLL.exists())
        self.winfsp_cb.setEnabled(not WINFSP_DLL.exists())
        if WINFSP_DLL.exists():
            self.winfsp_cb.setText("WinFsp driver already installed")

        for cb in (self.desktop_cb, self.startmenu_cb, self.autostart_cb, self.winfsp_cb):
            l0.addWidget(cb)
        l0.addStretch()
        self.stack.addWidget(p0)

        p1 = QtWidgets.QWidget()
        l1 = QtWidgets.QVBoxLayout(p1)
        l1.setSpacing(12)
        self.prog_label = QtWidgets.QLabel("Preparing installation...")
        self.prog_bar = QtWidgets.QProgressBar()
        self.prog_bar.setRange(0, 100)
        l1.addWidget(self.prog_label)
        l1.addWidget(self.prog_bar)
        l1.addStretch()
        self.stack.addWidget(p1)

        p2 = QtWidgets.QWidget()
        l2 = QtWidgets.QVBoxLayout(p2)
        l2.setSpacing(10)
        self.done_lbl = QtWidgets.QLabel(
            f"{APP_NAME} has been installed successfully!\n\n"
            "Launch TeleVault to complete the guided setup (API ID, API Hash, Telegram login, and interactive tutorial)."
        )
        self.done_lbl.setWordWrap(True)
        self.launch_cb = QtWidgets.QCheckBox("Launch TeleVault now")
        self.launch_cb.setChecked(True)
        l2.addWidget(self.done_lbl)
        l2.addWidget(self.launch_cb)
        l2.addStretch()
        self.stack.addWidget(p2)

        btns = QtWidgets.QHBoxLayout()
        self.back_btn = QtWidgets.QPushButton("Back")
        self.back_btn.hide()
        self.cancel_btn = QtWidgets.QPushButton("Cancel")
        self.action_btn = QtWidgets.QPushButton("Next")
        self.action_btn.setObjectName("PrimaryBtn")
        self.action_btn.setEnabled(False)
        btns.addWidget(self.cancel_btn)
        btns.addStretch()
        btns.addWidget(self.back_btn)
        btns.addWidget(self.action_btn)
        root.addLayout(btns)

        self.accept_radio.toggled.connect(self._sync_nav)
        self.decline_radio.toggled.connect(self._sync_nav)
        self.back_btn.clicked.connect(self._on_back)
        self.cancel_btn.clicked.connect(self.reject)
        self.action_btn.clicked.connect(self._on_action)
        self.progressSignal.connect(self._on_progress)
        self.finishedSignal.connect(self._on_finished)

        self._installed_exe: Path | None = None
        self._sync_nav()

    def _sync_nav(self) -> None:
        idx = self.stack.currentIndex()
        if idx == 0:
            self.sub.setText("Please review the License Agreement before continuing.")
            self.back_btn.hide()
            self.action_btn.setText("Next")
            self.action_btn.setEnabled(self.accept_radio.isChecked())
        elif idx == 1:
            self.sub.setText("Choose installation folder and shortcuts.")
            self.back_btn.show()
            self.back_btn.setEnabled(True)
            self.action_btn.setText("Install")
            self.action_btn.setEnabled(True)

    def _on_back(self) -> None:
        if self.stack.currentIndex() == 1:
            self.stack.setCurrentIndex(0)
            self._sync_nav()

    def _browse(self) -> None:
        chosen = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose Install Folder", self.dir_edit.text())
        if chosen:
            self.dir_edit.setText(str(Path(chosen) / APP_NAME))

    def _on_action(self) -> None:
        idx = self.stack.currentIndex()
        if idx == 0:
            if not self.accept_radio.isChecked():
                return
            self.stack.setCurrentIndex(1)
            self._sync_nav()
        elif idx == 1:
            self.stack.setCurrentIndex(2)
            self.sub.setText(f"Installing {APP_NAME} on your computer...")
            self.back_btn.hide()
            self.action_btn.setEnabled(False)
            self.cancel_btn.setEnabled(False)
            threading.Thread(target=self._run_install, daemon=True).start()
        elif idx == 3:
            if self.launch_cb.isChecked() and self._installed_exe and self._installed_exe.exists():
                subprocess.Popen([str(self._installed_exe)], cwd=str(self._installed_exe.parent))
            self.accept()

    def _on_progress(self, pct: int, msg: str) -> None:
        self.prog_bar.setValue(pct)
        self.prog_label.setText(msg)

    def _on_finished(self, ok: bool, msg: str) -> None:
        if not ok:
            QtWidgets.QMessageBox.critical(self, "Install Failed", msg)
            self.stack.setCurrentIndex(1)
            self.cancel_btn.setEnabled(True)
            self._sync_nav()
            return
        self.stack.setCurrentIndex(3)
        self.sub.setText(f"Completing the {APP_NAME} Setup Wizard.")
        self.action_btn.setText("Finish")
        self.action_btn.setEnabled(True)
        self.cancel_btn.hide()

    def _run_install(self) -> None:
        try:
            install_dir = Path(self.dir_edit.text().strip())
            install_dir.mkdir(parents=True, exist_ok=True)

            self.progressSignal.emit(10, "Stopping any running TeleVault instance...")
            subprocess.run(
                ["taskkill", "/F", "/IM", "TeleVault.exe"],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

            if self.winfsp_cb.isChecked() and not WINFSP_DLL.exists():
                self.progressSignal.emit(20, "Installing WinFsp filesystem driver...")
                subprocess.run(
                    [
                        "winget",
                        "install",
                        "--id",
                        "WinFsp.WinFsp",
                        "-e",
                        "--accept-package-agreements",
                        "--accept-source-agreements",
                    ],
                    check=False,
                )

            payload = _resource_path(PAYLOAD_NAME)
            if not payload.exists():
                raise FileNotFoundError(f"Installer payload missing: {payload}")

            self.progressSignal.emit(35, f"Extracting {APP_NAME} files...")
            with zipfile.ZipFile(payload, "r") as zf:
                members = zf.infolist()
                total = max(1, len(members))
                for i, member in enumerate(members, start=1):
                    zf.extract(member, install_dir)
                    if i % 20 == 0 or i == total:
                        pct = 35 + int((i / total) * 50)
                        self.progressSignal.emit(pct, f"Installing files ({i}/{total})...")

            exe_path = install_dir / "TeleVault.exe"
            if not exe_path.exists():
                raise FileNotFoundError(f"TeleVault.exe missing after extract in {install_dir}")

            self.progressSignal.emit(90, "Creating shortcuts and uninstall entry...")
            desktop_lnk = Path.home() / "Desktop" / f"{APP_NAME}.lnk"
            start_lnk = (
                Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
                / "Microsoft"
                / "Windows"
                / "Start Menu"
                / "Programs"
                / f"{APP_NAME}.lnk"
            )
            if self.desktop_cb.isChecked():
                _create_shortcut(desktop_lnk, exe_path, install_dir, exe_path)
            if self.startmenu_cb.isChecked():
                _create_shortcut(start_lnk, exe_path, install_dir, exe_path)

            _set_autostart(self.autostart_cb.isChecked(), exe_path)
            _register_uninstall(install_dir, exe_path)

            self._installed_exe = exe_path
            self.progressSignal.emit(100, "Completed.")
            self.finishedSignal.emit(True, "OK")
        except Exception as exc:
            self.finishedSignal.emit(False, str(exc))

def main() -> int:
    app = QtWidgets.QApplication(sys.argv)
    app.setStyleSheet(_INSTALLER_QSS)
    app.setWindowIcon(_build_televault_icon())
    dlg = InstallerDialog()
    dlg.show()
    return int(app.exec())

if __name__ == "__main__":
    raise SystemExit(main())
