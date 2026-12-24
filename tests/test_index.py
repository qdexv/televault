from pathlib import Path

import pytest

from tgdrive.index import (
    DirectoryNotEmptyError,
    DriveIndex,
    EntryAlreadyExistsError,
    EntryNotFoundError,
    is_ignored_system_path,
    normalize_path,
)
from tgdrive.telegram_backend import _FileSliceStream, is_valid_api_id

def test_api_id_validation():
    assert is_valid_api_id(12345678)
    assert not is_valid_api_id(None)
    assert not is_valid_api_id(0)
    assert not is_valid_api_id(1234567812345678)

def test_normalize_and_ignored():
    assert normalize_path("\\") == "/"
    assert normalize_path("\\Docs\\Sub\\file.txt") == "/Docs/Sub/file.txt"
    assert is_ignored_system_path("/desktop.ini")
    assert is_ignored_system_path("/Docs/Thumbs.db")
    assert not is_ignored_system_path("/Docs/report.pdf")

def test_crud_rename_and_manifest_roundtrip(tmp_path: Path):
    idx = DriveIndex(tmp_path / "index.db")
    try:
        idx.ensure_dirs("/Work/Projects")
        f1 = idx.create_entry("/Work/Projects/notes.txt", is_dir=False, size=42, msg_ids=[101], dirty=False, sync_state="synced")
        assert idx.get_by_path("\\work\\projects\\NOTES.TXT").id == f1.id

        with pytest.raises(DirectoryNotEmptyError):
            idx.delete_entry("/Work/Projects")

        renamed_dir, _ = idx.rename_entry("/Work/Projects", "/Work/Archive")
        assert renamed_dir.path == "/Work/Archive"
        moved = idx.get_by_path("/Work/Archive/notes.txt")
        assert moved is not None
        assert moved.msg_ids == [101]

        f2 = idx.create_entry("/Work/Archive/draft.txt", is_dir=False, size=10, msg_ids=[202], dirty=False, sync_state="synced")
        idx.update_entry(f2.id, sha256="deadbeefcafebabe" * 4)
        _, replaced_ids = idx.rename_entry("/Work/Archive/draft.txt", "/Work/Archive/notes.txt", replace=True)
        assert replaced_ids == [101]
        assert idx.get_by_path("/Work/Archive/notes.txt").id == f2.id

        assert idx.get_by_uid(f2.uid).id == f2.id
        assert [e.id for e in idx.get_by_hash("deadbeef")] == [f2.id]
        assert [e.id for e in idx.search(f2.uid)] == [f2.id]
        assert [e.id for e in idx.search("deadbeef")] == [f2.id]
        assert [e.id for e in idx.search("#202")] == [f2.id]

        manifest = idx.export_manifest()
        idx2 = DriveIndex(tmp_path / "index2.db")
        try:
            count = idx2.import_manifest(manifest)
            assert count >= 3
            restored = idx2.get_by_path("/Work/Archive/notes.txt")
            assert restored is not None
            assert restored.msg_ids == [202]
            assert restored.size == 10
        finally:
            idx2.close()
    finally:
        idx.close()

def test_collision_and_missing(tmp_path: Path):
    idx = DriveIndex(tmp_path / "index.db")
    try:
        idx.create_entry("/a.txt", is_dir=False)
        with pytest.raises(EntryAlreadyExistsError):
            idx.create_entry("/A.TXT", is_dir=False)
        with pytest.raises(EntryNotFoundError):
            idx.create_entry("/missing/b.txt", is_dir=False)
    finally:
        idx.close()

def test_file_slice_stream(tmp_path: Path):
    p = tmp_path / "big.bin"
    p.write_bytes(b"0123456789ABCDEF")
    s1 = _FileSliceStream(p, 0, 6, "part1")
    s2 = _FileSliceStream(p, 6, 10, "part2")
    try:
        assert s1.read() == b"012345"
        s1.seek(2)
        assert s1.read(2) == b"23"
        assert s2.read(4) == b"6789"
        assert s2.read() == b"ABCDEF"
    finally:
        s1.close()
        s2.close()
