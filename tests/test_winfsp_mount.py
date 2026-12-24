import os
import string
from pathlib import Path

import pytest

from tgdrive.index import DriveIndex
from tgdrive.winfsp_drive import mount_drive

def _pick_free_drive() -> str:
    for letter in reversed(string.ascii_uppercase):
        if letter in ("A", "B", "C", "D"):
            continue
        if not Path(f"{letter}:\\").exists():
            return f"{letter}:"
    raise RuntimeError("No free drive letter found")

class _FakeTg:
    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self.uploaded: list[int] = []
        self.deleted: list[list[int]] = []
        self.manifest_dirty = False

    def cache_path(self, entry_id: int) -> Path:
        return self.cache_dir / f"{entry_id}.bin"

    def retain_cache(self, entry_id: int) -> None:
        pass

    def release_cache(self, entry_id: int) -> None:
        pass

    def enqueue_upload(self, entry_id: int) -> None:
        self.uploaded.append(entry_id)

    def enqueue_delete(self, msg_ids: list[int]) -> None:
        self.deleted.append(list(msg_ids))

    def mark_manifest_dirty(self) -> None:
        self.manifest_dirty = True

    def ensure_cached(self, entry_id: int) -> Path:
        return self.cache_path(entry_id)

def test_winfsp_filesystem_operations(tmp_path: Path):
    drive = _pick_free_drive()
    cache_dir = tmp_path / "cache"
    idx = DriveIndex(tmp_path / "index.db")
    tg = _FakeTg(cache_dir)

    host, _ = mount_drive(
        idx,
        tg,
        drive_letter=drive,
        cache_dir=cache_dir,
        volume_label="TG Test",
    )
    root = Path(f"{drive}\\")
    try:
        docs = root / "Docs"
        docs.mkdir()
        assert [p.name for p in root.iterdir()] == ["Docs"]

        note = docs / "hello.txt"
        note.write_text("hello telegram drive!", encoding="utf-8")
        assert note.read_text(encoding="utf-8") == "hello telegram drive!"
        assert len(tg.uploaded) >= 1

        blob = docs / "data.bin"
        payload = bytes(range(256)) * 500
        blob.write_bytes(payload)
        assert blob.read_bytes() == payload

        renamed = docs / "renamed.txt"
        note.rename(renamed)
        assert not note.exists()
        assert renamed.read_text(encoding="utf-8") == "hello telegram drive!"

        archive = root / "Archive"
        docs.rename(archive)
        assert (archive / "renamed.txt").exists()

        with pytest.raises(OSError):
            archive.rmdir()

        (archive / "renamed.txt").unlink()
        (archive / "data.bin").unlink()
        archive.rmdir()
        assert list(root.iterdir()) == []
    finally:
        host.Unmount()
        host.Dispose()
        idx.close()
