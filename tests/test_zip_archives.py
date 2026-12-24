import asyncio
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

from tgdrive.config import AppConfig, ConfigStore
from tgdrive.index import DriveIndex
from tgdrive.telegram_backend import TelegramDriveService

class _FakeMediaMsg:
    def __init__(self, msg_id: int, data: bytes, caption: str, file_name: str) -> None:
        self.id = msg_id
        self.data = data
        self.message = caption
        self.file_name = file_name
        self.media = object()

class _FakeClient:
    def __init__(self) -> None:
        self.next_id = 100
        self.messages: dict[int, _FakeMediaMsg] = {}
        self.deleted: list[int] = []
        self.session = SimpleNamespace(dc_id=2)

    async def __call__(self, req):
        return True

    async def send_file(self, peer, *, file, caption="", force_document=True, **kwargs):
        self.next_id += 1
        mid = self.next_id
        if hasattr(file, "read"):
            data = file.read()
            name = getattr(file, "name", f"file_{mid}")
        else:
            data = getattr(file, "_test_bytes", b"")
            name = getattr(file, "name", f"file_{mid}")
        msg = _FakeMediaMsg(mid, data, caption, name)
        self.messages[mid] = msg
        return msg

    async def get_messages(self, peer, ids=None):
        if isinstance(ids, list):
            return [self.messages.get(i) for i in ids]
        return self.messages.get(ids)

    async def download_media(self, msg, file=None):
        if file is bytes:
            return msg.data
        file.write(msg.data)
        return file

    async def delete_messages(self, peer, ids):
        for i in ids:
            self.deleted.append(i)
            self.messages.pop(i, None)

def test_single_file_stored_as_zip_on_tg_and_restored_as_file(tmp_path: Path):
    store = ConfigStore(data_dir=tmp_path / "data")
    store.save(AppConfig(api_id=123456, api_hash="hash", zip_files=True, auto_evict=True))
    idx = DriveIndex(store.index_path)
    svc = TelegramDriveService(store, idx)
    fake_client = _FakeClient()
    svc._client = fake_client
    svc._peer = object()

    async def _fake_parallel_slice(entry_id, path, offset, length, name, base_sent, memory_bytes=None):
        if memory_bytes is not None:
            raw = memory_bytes[offset : offset + length]
        else:
            with open(path, "rb") as fp:
                fp.seek(offset)
                raw = fp.read(length)
        return SimpleNamespace(name=name, _test_bytes=raw)

    svc._parallel_upload_slice = _fake_parallel_slice

    try:
        entry = idx.create_entry("/notes.txt", is_dir=False, size=18, dirty=True, sync_state="pending")
        payload = b"hello zip storage!" * 10
        svc.cache_path(entry.id).write_bytes(payload)
        idx.update_entry(entry.id, size=len(payload))

        updated = asyncio.run(svc._upload_entry(entry.id))
        assert updated.archive_format == "zip"
        assert updated.archive_member == "notes.txt"
        assert len(updated.msg_ids) == 1
        assert not svc.cache_path(entry.id).exists()

        tg_msg = fake_client.messages[updated.msg_ids[0]]
        assert tg_msg.file_name == "notes.txt.zip"
        meta = json.loads(tg_msg.message.split(" ", 1)[1])
        assert meta["archive"] == "zip"

        restored_path = asyncio.run(svc._download_entry(entry.id))
        assert restored_path.read_bytes() == payload
    finally:
        idx.close()

def test_folder_bundle_stored_as_one_zip_and_shown_as_folder(tmp_path: Path):
    store = ConfigStore(data_dir=tmp_path / "data")
    store.save(AppConfig(api_id=123456, api_hash="hash", zip_files=True))
    idx = DriveIndex(store.index_path)
    svc = TelegramDriveService(store, idx)
    fake_client = _FakeClient()
    svc._client = fake_client
    svc._peer = object()

    async def _fake_parallel_slice(entry_id, path, offset, length, name, base_sent, memory_bytes=None):
        if memory_bytes is not None:
            raw = memory_bytes[offset : offset + length]
        else:
            with open(path, "rb") as fp:
                fp.seek(offset)
                raw = fp.read(length)
        return SimpleNamespace(name=name, _test_bytes=raw)

    svc._parallel_upload_slice = _fake_parallel_slice

    src_dir = tmp_path / "src_project"
    (src_dir / "sub").mkdir(parents=True)
    (src_dir / "readme.md").write_text("# Project", encoding="utf-8")
    (src_dir / "sub" / "code.py").write_text("print('hi')\n", encoding="utf-8")

    try:
        items = [
            ("readme.md", src_dir / "readme.md"),
            ("sub/code.py", src_dir / "sub" / "code.py"),
        ]
        entries = asyncio.run(svc._upload_folder_bundle_async("/MyProject", items))
        assert len(entries) == 2
        assert len(fake_client.messages) == 1
        bundle_msg = next(iter(fake_client.messages.values()))
        assert bundle_msg.file_name == "MyProject.zip"

        assert idx.get_by_path("/MyProject").is_dir
        assert idx.get_by_path("/MyProject/sub").is_dir
        readme = idx.get_by_path("/MyProject/readme.md")
        code = idx.get_by_path("/MyProject/sub/code.py")
        assert readme is not None and readme.archive_format == "bundle_zip"
        assert code is not None and code.msg_ids == readme.msg_ids

        assert not svc.cache_path(readme.id).exists()
        assert not svc.cache_path(code.id).exists()
        asyncio.run(svc._download_entry(readme.id))
        assert svc.cache_path(readme.id).read_text(encoding="utf-8") == "# Project"
        assert not svc.cache_path(code.id).exists()
        svc.evict_entry_sync(readme.id)
        assert not svc.cache_path(readme.id).exists()

        asyncio.run(svc._download_entry(code.id))
        assert svc.cache_path(code.id).read_text(encoding="utf-8") == "print('hi')\n"

        rem_ids = idx.delete_entry("/MyProject/readme.md")
        assert idx.filter_unreferenced_msg_ids(rem_ids) == []

        rem_ids2 = idx.delete_entry("/MyProject/sub/code.py")
        assert idx.filter_unreferenced_msg_ids(rem_ids2) == [bundle_msg.id]
    finally:
        idx.close()
