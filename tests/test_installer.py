from pathlib import Path
from unittest import mock

import pytest

from build_installer import _build_uninstaller
from installer import setup_app


def test_register_uninstall_uses_exe_not_bat(tmp_path: Path):
    install_dir = tmp_path / "TeleVault"
    install_dir.mkdir()
    exe_path = install_dir / "TeleVault.exe"
    exe_path.write_bytes(b"app")
    uninstall_exe = install_dir / "Uninstall.exe"
    uninstall_exe.write_bytes(b"uninst")
    stale_bat = install_dir / "uninstall_televault.bat"
    stale_bat.write_text("@echo off\n", encoding="utf-8")

    recorded: dict[str, object] = {}

    class _FakeKey:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    def _fake_create_key(root, subkey):
        recorded["subkey"] = subkey
        return _FakeKey()

    def _fake_set_value(key, name, reserved, typ, val):
        recorded[name] = val

    with mock.patch.object(setup_app.winreg, "CreateKey", side_effect=_fake_create_key):
        with mock.patch.object(setup_app.winreg, "SetValueEx", side_effect=_fake_set_value):
            setup_app._register_uninstall(install_dir, exe_path)

    assert not stale_bat.exists()
    assert recorded["UninstallString"] == f'"{uninstall_exe}"'
    assert not str(recorded["UninstallString"]).lower().endswith(".bat\"")


def test_uninstaller_compiles(tmp_path: Path):
    ico = Path(__file__).resolve().parent.parent / "build_tools" / "televault.ico"
    if not ico.exists():
        pytest.skip("icon not generated yet")
    out_exe = _build_uninstaller(tmp_path / "Uninstall.exe", ico)
    assert out_exe.exists()
    assert out_exe.stat().st_size > 10_000
