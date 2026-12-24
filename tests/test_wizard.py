import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from installer.setup_app import InstallerDialog
from tgdrive.config import ConfigStore
from tgdrive.desktop.wizard import SetupWizard, TutorialDialog

def test_setup_wizard_api_validation_and_tutorial(tmp_path: Path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    store = ConfigStore(data_dir=tmp_path / "data")

    wiz = SetupWizard(store)
    try:
        assert wiz.stack.currentIndex() == 0
        wiz._go_next()
        assert wiz.stack.currentIndex() == 1

        wiz.api_id_edit.setText("1234567812345678")
        wiz.api_hash_edit.setText("abcdef1234567890abcdef1234567890")
        wiz._go_next()
        assert wiz.stack.currentIndex() == 1
        assert "Invalid API ID" in wiz.api_err_lbl.text()

        wiz.api_id_edit.setText("12345678")
        wiz._go_next()
        assert wiz.stack.currentIndex() == 2
        saved = store.load()
        assert saved.api_id == 12345678
    finally:
        wiz.close()

    tut = TutorialDialog("T:")
    try:
        assert tut.page_ind.text() == "1 / 4"
        tut._next()
        tut._next()
        tut._next()
        assert tut.page_ind.text() == "4 / 4"
    finally:
        tut.close()

    inst = InstallerDialog()
    try:
        assert inst.stack.currentIndex() == 0
        assert not inst.windowIcon().isNull()
        assert not inst.action_btn.isEnabled()
        inst.accept_radio.setChecked(True)
        assert inst.action_btn.isEnabled()
        inst._on_action()
        assert inst.stack.currentIndex() == 1
        assert inst.action_btn.text() == "Install"
    finally:
        inst.close()
    app.processEvents()
