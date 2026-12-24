import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets

from tgdrive.config import AppConfig, ConfigStore
from tgdrive.controller import DriveController
from tgdrive.desktop.app import TgDriveDesktopWindow

def test_desktop_window_tray_hide_and_browse(tmp_path: Path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    store = ConfigStore(data_dir=tmp_path / "data")
    store.save(
        AppConfig(
            api_id=12345678,
            api_hash="abcd1234secret9999",
            channel_id=99887766,
            channel_title="TG Drive",
            drive_letter="T:",
        )
    )
    ctrl = DriveController(store)
    ctrl.index.ensure_dirs("/Work")
    f = ctrl.index.create_entry(
        "/Work/report.txt",
        is_dir=False,
        size=100,
        msg_ids=[42],
        dirty=False,
        sync_state="synced",
    )
    ctrl.index.update_entry(f.id, sha256="abcdef0123456789" * 4)

    win = TgDriveDesktopWindow(ctrl, auto_mount=False)
    try:
        win.show()
        assert win.isVisible()
        assert win.table.rowCount() == 1
        assert win.table.item(0, 0).text() == "Work"

        win._navigate_to("/Work")
        assert win.table.rowCount() == 1
        assert win.table.item(0, 0).text() == "report.txt"
        assert "TG-" in win.table.item(0, 1).text()
        assert "#42" in win.table.item(0, 5).text()

        assert win.tray_menu is not None
        assert len(win.tray_menu.actions()) >= 5
        ev = QtGui.QCloseEvent()
        win.closeEvent(ev)
        assert not ev.isAccepted()
        assert not win.isVisible()

        win.bring_to_front()
        assert win.isVisible()
    finally:
        win._force_quit = True
        win._poll_timer.stop()
        win.tray.hide()
        win.close()
        ctrl.shutdown()
        app.processEvents()
