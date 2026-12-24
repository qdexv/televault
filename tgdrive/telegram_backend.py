from __future__ import annotations

import asyncio
import getpass
import hashlib
import io
import json
import os
import shutil
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

from telethon import TelegramClient, helpers
from telethon.errors import FloodWaitError, SessionPasswordNeededError
from telethon.network import MTProtoSender
from telethon.tl import custom, functions, types
from telethon.tl.alltlobjects import LAYER
from telethon.tl.functions.channels import CreateChannelRequest
from telethon.tl.types import Channel, InputMessagesFilterPinned, InputPeerChannel

from tgdrive.config import (
    CHUNK_SIZE_BYTES,
    FILE_CAPTION_PREFIX,
    MANIFEST_MARKER,
    AppConfig,
    ConfigStore,
)
from tgdrive.fast_crypto import install_fast_aes_ige
from tgdrive.index import DriveIndex, FileEntry, is_ignored_system_path

_PART_SIZE_BYTES = 512 * 1024

_INCOMPRESSIBLE_EXTS = frozenset(
    {
        ".zip", ".7z", ".rar", ".gz", ".xz", ".bz2", ".zst", ".lz4",
        ".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".avif",
        ".mp4", ".mkv", ".webm", ".mov", ".avi", ".mp3", ".aac", ".ogg", ".flac", ".m4a",
        ".pdf", ".apk", ".ipa", ".whl",
    }
)

def _zip_compression_for(filename: str) -> int:
    ext = Path(filename).suffix.lower()
    return zipfile.ZIP_STORED if ext in _INCOMPRESSIBLE_EXTS else zipfile.ZIP_DEFLATED

class _FileSliceStream(io.RawIOBase):

    def __init__(self, path: Path, offset: int, length: int, name: str) -> None:
        super().__init__()
        self._fp = open(path, "rb")
        self._offset = offset
        self._length = length
        self._pos = 0
        self.name = name
        self._fp.seek(offset)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        remaining = self._length - self._pos
        if remaining <= 0:
            return b""
        to_read = remaining if size is None or size < 0 else min(size, remaining)
        data = self._fp.read(to_read)
        self._pos += len(data)
        return data

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            target = offset
        elif whence == io.SEEK_CUR:
            target = self._pos + offset
        elif whence == io.SEEK_END:
            target = self._length + offset
        else:
            raise ValueError(f"Unsupported whence: {whence}")
        target = max(0, min(self._length, target))
        self._pos = target
        self._fp.seek(self._offset + target)
        return self._pos

    def tell(self) -> int:
        return self._pos

    def close(self) -> None:
        if not self.closed:
            self._fp.close()
        super().close()

def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        while True:
            chunk = fp.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()

def is_valid_api_id(value: int | None) -> bool:
    return value is not None and 1 <= value <= 2_147_483_647

async def ensure_authorized_client(
    store: ConfigStore,
    cfg: AppConfig,
    *,
    interactive: bool = True,
    log: Callable[[str], None] | None = None,
) -> tuple[TelegramClient, AppConfig]:
    emit = log or print
    if cfg.api_id is not None and not is_valid_api_id(cfg.api_id):
        emit("Saved api_id is out of 32-bit range (looks pasted twice). Please re-enter it.")
        cfg.api_id = None
        store.save(cfg)

    if not cfg.api_id or not cfg.api_hash:
        if not interactive:
            raise RuntimeError("Missing or invalid api_id/api_hash. Run `tgdrive login` first.")
        emit("Get your API ID and API Hash from https://my.telegram.org")
        while not is_valid_api_id(cfg.api_id):
            raw_id = input("Telegram api_id: ").strip()
            if raw_id.isdigit() and is_valid_api_id(int(raw_id)):
                cfg.api_id = int(raw_id)
            else:
                emit("api_id must be a positive 32-bit integer (typically 7-10 digits).")
        while not cfg.api_hash:
            raw_hash = input("Telegram api_hash: ").strip()
            if raw_hash:
                cfg.api_hash = raw_hash
        store.save(cfg)

    client = TelegramClient(str(store.session_path), int(cfg.api_id), str(cfg.api_hash))
    await client.connect()
    if not await client.is_user_authorized():
        if not interactive:
            await client.disconnect()
            raise RuntimeError("Telegram session not authorized. Run `tgdrive login` first.")
        phone = input("Phone number (with country code, e.g. +1...): ").strip()
        await client.send_code_request(phone)
        code = input("Telegram login code: ").strip()
        try:
            await client.sign_in(phone=phone, code=code)
        except SessionPasswordNeededError:
            pw = getpass.getpass("2FA password: ")
            await client.sign_in(password=pw)
        store.save(cfg)
    return client, cfg

async def ensure_private_channel(
    client: TelegramClient,
    store: ConfigStore,
    cfg: AppConfig,
    log: Callable[[str], None] | None = None,
) -> tuple[InputPeerChannel, AppConfig]:
    emit = log or print

    if cfg.channel_id and cfg.channel_access_hash:
        try:
            peer = InputPeerChannel(int(cfg.channel_id), int(cfg.channel_access_hash))
            entity = await client.get_entity(peer)
            if isinstance(entity, Channel):
                return InputPeerChannel(entity.id, entity.access_hash), cfg
        except Exception:
            pass

    async for dialog in client.iter_dialogs():
        entity = dialog.entity
        if not isinstance(entity, Channel):
            continue
        if getattr(entity, "megagroup", False):
            continue
        if getattr(entity, "username", None):
            continue
        if not getattr(entity, "creator", False):
            continue
        if entity.title == cfg.channel_title:
            cfg.channel_id = int(entity.id)
            cfg.channel_access_hash = int(entity.access_hash)
            store.save(cfg)
            emit(f"Connected existing private channel '{entity.title}' (id={entity.id})")
            return InputPeerChannel(entity.id, entity.access_hash), cfg

    result = await client(
        CreateChannelRequest(
            title=cfg.channel_title,
            about="Private TG Drive storage channel (auto-created)",
            megagroup=False,
            broadcast=True,
        )
    )
    channel = result.chats[0]
    cfg.channel_id = int(channel.id)
    cfg.channel_access_hash = int(channel.access_hash)
    store.save(cfg)
    emit(f"Created private channel '{channel.title}' (id={channel.id})")
    return InputPeerChannel(channel.id, channel.access_hash), cfg

class _SenderPool:

    def __init__(
        self,
        client: TelegramClient,
        max_senders: int,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self._client = client
        self._max_senders = max(1, max_senders)
        self._log = log or (lambda m: None)
        self._available: asyncio.Queue = asyncio.Queue()
        self._all_senders: list = []
        self._created = 0
        self._lock = asyncio.Lock()
        self._disabled = False

    async def _open_sender(self) -> MTProtoSender:
        session = self._client.session
        sender = MTProtoSender(session.auth_key, loggers=self._client._log)
        await sender.connect(
            self._client._connection(
                session.server_address,
                session.port,
                session.dc_id,
                loggers=self._client._log,
                proxy=self._client._proxy,
                local_addr=self._client._local_addr,
            )
        )
        init_req = functions.InvokeWithLayerRequest(
            LAYER,
            functions.InvokeWithoutUpdatesRequest(self._client._init_request),
        )
        await sender.send(init_req)
        return sender

    async def warm(self, count: int) -> int:
        target = min(count, self._max_senders)
        opened = 0
        for _ in range(target):
            try:
                sender = await self._open_sender()
                async with self._lock:
                    self._created += 1
                    self._all_senders.append(sender)
                await self._available.put(sender)
                opened += 1
            except Exception as exc:
                self._log(f"[pool] socket init failed ({opened}/{target}): {exc}")
                if opened == 0:
                    self._disabled = True
                break
        return opened

    async def acquire(self):
        if self._disabled:
            return None
        try:
            return self._available.get_nowait()
        except asyncio.QueueEmpty:
            pass

        async with self._lock:
            if self._created < self._max_senders and not self._disabled:
                try:
                    sender = await self._open_sender()
                    self._created += 1
                    self._all_senders.append(sender)
                    return sender
                except Exception as exc:
                    self._log(f"[pool] extra socket failed: {exc}")
                    if self._created == 0:
                        self._disabled = True
                        return None

        if self._disabled:
            return None
        return await self._available.get()

    async def release(self, sender, *, broken: bool = False) -> None:
        if sender is None:
            return
        if broken:
            async with self._lock:
                if sender in self._all_senders:
                    self._all_senders.remove(sender)
                    self._created = max(0, self._created - 1)
            try:
                await sender.disconnect()
            except Exception:
                pass
            return
        await self._available.put(sender)

    async def close(self) -> None:
        async with self._lock:
            senders = list(self._all_senders)
            self._all_senders.clear()
            self._created = 0
        for sender in senders:
            try:
                await sender.disconnect()
            except Exception:
                pass

class TelegramDriveService:

    def __init__(
        self,
        store: ConfigStore,
        index: DriveIndex,
        *,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.store = store
        self.index = index
        self.log = log or (lambda msg: None)
        self.cfg = store.load()
        self.crypto_backend = install_fast_aes_ige()

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._startup_error: BaseException | None = None

        self._client: TelegramClient | None = None
        self._peer: InputPeerChannel | None = None
        self._sender_pool: _SenderPool | None = None

        self._upload_queue: asyncio.Queue[int] | None = None
        self._delete_queue: asyncio.Queue[list[int]] | None = None
        self._manifest_dirty = False
        self._stop_event: asyncio.Event | None = None
        self._worker_tasks: list[asyncio.Task] = []

        self._download_locks: dict[int, asyncio.Lock] = {}
        self._upload_locks: dict[int, asyncio.Lock] = {}
        self._open_cache_handles: dict[int, int] = {}
        self._cache_ref_lock = threading.Lock()

        self._active_uploads: set[int] = set()
        self._queued_uploads: set[int] = set()
        self._transfer_lock = threading.Lock()
        self._transfer_progress: dict[int, dict] = {}

    def cache_path(self, entry_id: int) -> Path:
        return self.store.cache_dir / f"{entry_id}.bin"

    def retain_cache(self, entry_id: int) -> None:
        with self._cache_ref_lock:
            self._open_cache_handles[entry_id] = (
                self._open_cache_handles.get(entry_id, 0) + 1
            )

    def release_cache(self, entry_id: int) -> None:
        with self._cache_ref_lock:
            count = self._open_cache_handles.get(entry_id, 0)
            if count <= 1:
                self._open_cache_handles.pop(entry_id, None)
            else:
                self._open_cache_handles[entry_id] = count - 1

    def get_active_transfers(self) -> list[dict]:
        now = time.monotonic()
        with self._transfer_lock:
            out: list[dict] = []
            for eid, info in self._transfer_progress.items():
                elapsed = max(0.05, now - info["started_at"])
                sent = info["sent"]
                total = info["total"]
                out.append(
                    {
                        "entry_id": eid,
                        "uid": info["uid"],
                        "path": info["path"],
                        "sent": sent,
                        "total": total,
                        "percent": round((sent / total) * 100, 1) if total > 0 else 0.0,
                        "speed_bps": int(sent / elapsed),
                    }
                )
            return out

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._ready.clear()
        self._startup_error = None
        self._thread = threading.Thread(
            target=self._run_loop,
            name="tgdrive-telethon",
            daemon=True,
        )
        self._thread.start()
        if not self._ready.wait(timeout=60.0):
            raise RuntimeError("Telegram backend timed out during startup")
        if self._startup_error is not None:
            raise RuntimeError(
                f"Telegram backend failed to start: {self._startup_error}"
            ) from self._startup_error
        if self._loop is None or self._client is None or self._peer is None:
            raise RuntimeError("Telegram backend timed out during startup")

    def stop(self, flush_timeout: float = 30.0) -> None:
        if self._loop is None or not self._loop.is_running():
            return
        fut = asyncio.run_coroutine_threadsafe(
            self._shutdown_async(flush_timeout),
            self._loop,
        )
        try:
            fut.result(timeout=flush_timeout + 10.0)
        except Exception as exc:
            self.log(f"[warn] shutdown wait: {exc}")
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._async_main())
        except BaseException as exc:
            self._startup_error = exc
            self._ready.set()
        finally:
            loop.close()

    async def _async_main(self) -> None:
        self._stop_event = asyncio.Event()
        self._upload_queue = asyncio.Queue()
        self._delete_queue = asyncio.Queue()

        self._client, self.cfg = await ensure_authorized_client(
            self.store,
            self.cfg,
            interactive=False,
            log=self.log,
        )
        self._peer, self.cfg = await ensure_private_channel(
            self._client,
            self.store,
            self.cfg,
            log=self.log,
        )

        pool_size = min(
            24,
            max(self.cfg.chunk_concurrency * 2, self.cfg.upload_workers * 2, 16),
        )
        self._sender_pool = _SenderPool(self._client, max_senders=pool_size, log=self.log)
        warmed = await self._sender_pool.warm(min(pool_size, 4))
        if warmed > 0 and warmed < pool_size:
            asyncio.create_task(self._sender_pool.warm(min(pool_size - warmed, 8)))
        self.log(
            f"[turbo] crypto={self.crypto_backend}, upload_workers={self.cfg.upload_workers}, "
            f"chunk_concurrency={self.cfg.chunk_concurrency}, sockets={warmed}/{pool_size}"
        )

        for pending in self.index.list_pending_uploads():
            if self.cache_path(pending.id).exists():
                self._queued_uploads.add(pending.id)
                await self._upload_queue.put(pending.id)

        worker_count = max(1, min(12, int(self.cfg.upload_workers)))
        self._worker_tasks = [
            asyncio.create_task(self._upload_worker(idx), name=f"upload-worker-{idx}")
            for idx in range(worker_count)
        ] + [
            asyncio.create_task(self._delete_worker(), name="delete-worker"),
            asyncio.create_task(self._manifest_worker(), name="manifest-worker"),
        ]
        self._ready.set()

        await self._stop_event.wait()
        for task in self._worker_tasks:
            task.cancel()
        await asyncio.gather(*self._worker_tasks, return_exceptions=True)
        if self._sender_pool is not None:
            await self._sender_pool.close()
        if self._client is not None:
            await self._client.disconnect()

    async def _shutdown_async(self, flush_timeout: float) -> None:
        deadline = time.monotonic() + flush_timeout
        if self._upload_queue is not None:
            while (
                (not self._upload_queue.empty() or self._active_uploads)
                and time.monotonic() < deadline
            ):
                await asyncio.sleep(0.25)
        if self._delete_queue is not None:
            while not self._delete_queue.empty() and time.monotonic() < deadline:
                await asyncio.sleep(0.2)
        if self._manifest_dirty:
            try:
                await self._publish_manifest()
            except Exception as exc:
                self.log(f"[warn] manifest publish on shutdown failed: {exc}")
        if self._stop_event is not None:
            self._stop_event.set()

    def enqueue_upload(self, entry_id: int) -> None:
        if self._loop and self._upload_queue:
            def _put() -> None:
                if entry_id in self._queued_uploads or entry_id in self._active_uploads:
                    return
                self._queued_uploads.add(entry_id)
                self._upload_queue.put_nowait(entry_id)

            self._loop.call_soon_threadsafe(_put)

    def enqueue_delete(self, msg_ids: list[int]) -> None:
        if msg_ids and self._loop and self._delete_queue:
            self._loop.call_soon_threadsafe(self._delete_queue.put_nowait, list(msg_ids))

    def mark_manifest_dirty(self) -> None:
        if self._loop:
            def _mark() -> None:
                self._manifest_dirty = True
            self._loop.call_soon_threadsafe(_mark)

    def ensure_cached(self, entry_id: int, timeout: float = 600.0) -> Path:
        local = self.cache_path(entry_id)
        entry = self.index.get_by_id(entry_id)
        if entry is None:
            raise FileNotFoundError(f"Entry {entry_id} missing")
        if entry.size == 0:
            local.parent.mkdir(parents=True, exist_ok=True)
            if not local.exists():
                local.write_bytes(b"")
            return local
        if local.exists() and local.stat().st_size == entry.size:
            return local
        if not entry.msg_ids:
            if local.exists():
                return local
            raise FileNotFoundError(f"No Telegram message IDs for {entry.path}")
        if self._loop is None:
            raise RuntimeError("Telegram service not running")
        fut = asyncio.run_coroutine_threadsafe(
            self._download_entry(entry_id),
            self._loop,
        )
        return fut.result(timeout=timeout)

    def sync_from_channel(self, timeout: float = 120.0) -> int:
        if self._loop is None:
            raise RuntimeError("Telegram service not running")
        fut = asyncio.run_coroutine_threadsafe(self._sync_from_channel_async(), self._loop)
        return fut.result(timeout=timeout)

    def upload_now(self, entry_id: int, timeout: float = 3600.0) -> FileEntry:
        if self._loop is None:
            raise RuntimeError("Telegram service not running")
        fut = asyncio.run_coroutine_threadsafe(self._upload_entry(entry_id), self._loop)
        return fut.result(timeout=timeout)

    def upload_folder_bundle(
        self,
        folder_path: str,
        items: list[tuple[str, Path]],
        *,
        timeout: float = 3600.0,
    ) -> list[FileEntry]:
        if self._loop is None:
            raise RuntimeError("Telegram service not running")
        fut = asyncio.run_coroutine_threadsafe(
            self._upload_folder_bundle_async(folder_path, items),
            self._loop,
        )
        return fut.result(timeout=timeout)

    async def _upload_worker(self, worker_id: int) -> None:
        assert self._upload_queue is not None
        while True:
            entry_id = await self._upload_queue.get()
            self._queued_uploads.discard(entry_id)
            self._active_uploads.add(entry_id)
            try:
                await self._upload_entry(entry_id, worker_id=worker_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.log(f"[error] worker-{worker_id} entry {entry_id}: {exc}")
                try:
                    self.index.update_entry(
                        entry_id,
                        sync_state="error",
                        last_error=str(exc),
                    )
                except Exception:
                    pass
            finally:
                self._active_uploads.discard(entry_id)
                with self._transfer_lock:
                    self._transfer_progress.pop(entry_id, None)
                self._upload_queue.task_done()

    async def _delete_worker(self) -> None:
        assert self._delete_queue is not None
        assert self._client is not None
        assert self._peer is not None
        while True:
            msg_ids = await self._delete_queue.get()
            try:
                if msg_ids:
                    await self._with_flood_retry(
                        lambda: self._client.delete_messages(self._peer, msg_ids)
                    )
                    self._manifest_dirty = True
                    self.log(f"[tg] deleted {len(msg_ids)} message(s)")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.log(f"[warn] failed deleting Telegram messages {msg_ids}: {exc}")
            finally:
                self._delete_queue.task_done()

    async def _manifest_worker(self) -> None:
        while True:
            await asyncio.sleep(3.0)
            if self._manifest_dirty and not self._active_uploads:
                try:
                    await self._publish_manifest()
                    self._manifest_dirty = False
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.log(f"[warn] manifest sync failed: {exc}")

    async def _with_flood_retry(self, coro_factory: Callable[[], object]):
        while True:
            try:
                return await coro_factory()
            except FloodWaitError as exc:
                wait_s = int(getattr(exc, "seconds", 5)) + 1
                self.log(f"[tg] rate-limited, waiting {wait_s}s...")
                await asyncio.sleep(wait_s)

    async def _send_part_with_pool(self, request) -> bool:
        assert self._client is not None
        while True:
            sender = await self._sender_pool.acquire() if self._sender_pool else None
            if sender is None:
                return bool(await self._with_flood_retry(lambda: self._client(request)))
            broken = False
            try:
                res = await sender.send(request)
                return bool(res)
            except FloodWaitError as exc:
                wait_s = int(getattr(exc, "seconds", 5)) + 1
                self.log(f"[tg] part rate-limited, waiting {wait_s}s...")
                await asyncio.sleep(wait_s)
            except (ConnectionError, OSError, asyncio.TimeoutError):
                broken = True
                await asyncio.sleep(0.2)
            finally:
                if self._sender_pool is not None:
                    await self._sender_pool.release(sender, broken=broken)

    async def _parallel_upload_slice(
        self,
        entry_id: int,
        local: Path | None,
        offset: int,
        part_len: int,
        part_name: str,
        base_sent: int,
        *,
        memory_bytes: bytes | None = None,
    ):
        part_size = _PART_SIZE_BYTES
        part_count = max(1, (part_len + part_size - 1) // part_size)
        is_big = part_len > 10 * 1024 * 1024
        file_id = helpers.generate_random_long()
        hash_md5 = hashlib.md5()

        concurrency = max(1, min(16, int(self.cfg.chunk_concurrency)))
        work_q: asyncio.Queue[tuple[int, bytes] | None] = asyncio.Queue(
            maxsize=concurrency * 2
        )

        async def _reader() -> None:
            if memory_bytes is not None:
                pos = offset
                remaining = part_len
                for idx in range(part_count):
                    to_read = min(part_size, remaining)
                    data = memory_bytes[pos : pos + to_read]
                    pos += len(data)
                    remaining -= len(data)
                    if not is_big:
                        hash_md5.update(data)
                    await work_q.put((idx, data))
            else:
                assert local is not None

                def _read_chunk(fp, size: int) -> bytes:
                    return fp.read(size)

                with open(local, "rb") as fp:
                    fp.seek(offset)
                    remaining = part_len
                    for idx in range(part_count):
                        to_read = min(part_size, remaining)
                        data = await asyncio.to_thread(_read_chunk, fp, to_read)
                        if not data:
                            raise RuntimeError(f"Unexpected EOF reading {local}")
                        remaining -= len(data)
                        if not is_big:
                            hash_md5.update(data)
                        await work_q.put((idx, data))
            for _ in range(concurrency):
                await work_q.put(None)

        sent_lock = asyncio.Lock()
        sent_in_slice = 0

        async def _chunk_worker() -> None:
            nonlocal sent_in_slice
            while True:
                item = await work_q.get()
                if item is None:
                    work_q.task_done()
                    return
                idx, data = item
                try:
                    if is_big:
                        req = functions.upload.SaveBigFilePartRequest(
                            file_id, idx, part_count, data
                        )
                    else:
                        req = functions.upload.SaveFilePartRequest(
                            file_id, idx, data
                        )
                    ok = await self._send_part_with_pool(req)
                    if not ok:
                        raise RuntimeError(f"Failed to upload file part {idx}/{part_count}")
                    async with sent_lock:
                        sent_in_slice += len(data)
                        with self._transfer_lock:
                            if entry_id in self._transfer_progress:
                                self._transfer_progress[entry_id]["sent"] = (
                                    base_sent + sent_in_slice
                                )
                finally:
                    work_q.task_done()

        reader_task = asyncio.create_task(_reader())
        workers = [asyncio.create_task(_chunk_worker()) for _ in range(concurrency)]
        try:
            await asyncio.gather(reader_task, *workers)
        except Exception:
            reader_task.cancel()
            for w in workers:
                w.cancel()
            await asyncio.gather(reader_task, *workers, return_exceptions=True)
            raise

        if is_big:
            return types.InputFileBig(file_id, part_count, part_name)
        return custom.InputSizedFile(
            file_id, part_count, part_name, md5=hash_md5, size=part_len
        )

    async def _upload_entry(self, entry_id: int, *, worker_id: int = 0) -> FileEntry:
        lock = self._upload_locks.setdefault(entry_id, asyncio.Lock())
        async with lock:
            return await self._upload_entry_locked(entry_id, worker_id=worker_id)

    async def _upload_entry_locked(self, entry_id: int, *, worker_id: int = 0) -> FileEntry:
        assert self._client is not None and self._peer is not None
        entry = self.index.get_by_id(entry_id)
        if entry is None:
            raise FileNotFoundError(entry_id)
        if entry.is_dir or is_ignored_system_path(entry.path):
            return entry

        local = self.cache_path(entry_id)
        if not local.exists():
            raise FileNotFoundError(f"Staging file missing for {entry.path}")

        actual_size = local.stat().st_size
        if actual_size == 0:
            return self.index.update_entry(
                entry_id,
                size=0,
                dirty=False,
                sync_state="local_only",
                clear_error=True,
            )

        sha = entry.sha256 or await asyncio.to_thread(compute_sha256, local)
        self.index.update_entry(
            entry_id,
            sync_state="uploading",
            sha256=sha,
            clear_error=True,
        )
        old_msg_ids = list(entry.msg_ids)

        with self._transfer_lock:
            self._transfer_progress[entry_id] = {
                "uid": entry.uid,
                "path": entry.path,
                "sent": 0,
                "total": actual_size,
                "started_at": time.monotonic(),
            }

        started = time.monotonic()
        use_zip = bool(self.cfg.zip_files)
        upload_source: Path | None = local
        memory_zip_bytes: bytes | None = None
        temp_zip: Path | None = None
        archive_format = "raw"
        archive_member: str | None = None

        if use_zip:
            comp = _zip_compression_for(entry.name)
            if actual_size <= 16 * 1024 * 1024:
                def _build_mem_zip() -> bytes:
                    buf = io.BytesIO()
                    with zipfile.ZipFile(buf, "w", compression=comp, compresslevel=1) as zf:
                        zf.write(local, arcname=entry.name)
                    return buf.getvalue()

                memory_zip_bytes = await asyncio.to_thread(_build_mem_zip)
                upload_source = None
            else:
                temp_zip = self.store.cache_dir / f"{entry_id}.upload.zip"

                def _build_single_zip() -> None:
                    with zipfile.ZipFile(temp_zip, "w", compression=comp, compresslevel=1) as zf:
                        zf.write(local, arcname=entry.name)

                await asyncio.to_thread(_build_single_zip)
                upload_source = temp_zip
            archive_format = "zip"
            archive_member = entry.name

        try:
            upload_size = (
                len(memory_zip_bytes)
                if memory_zip_bytes is not None
                else upload_source.stat().st_size
            )
            with self._transfer_lock:
                self._transfer_progress[entry_id] = {
                    "uid": entry.uid,
                    "path": entry.path,
                    "sent": 0,
                    "total": upload_size,
                    "started_at": time.monotonic(),
                }

            total_parts = max(1, (upload_size + CHUNK_SIZE_BYTES - 1) // CHUNK_SIZE_BYTES)
            new_msg_ids: list[int] = []
            tg_base_name = f"{entry.name}.zip" if use_zip else entry.name
            self.log(
                f"[up:w{worker_id}] {entry.uid} {entry.path} "
                f"({actual_size:,} B -> {upload_size:,} B {archive_format}, sha256={sha[:12]})"
            )

            for part_idx in range(total_parts):
                offset = part_idx * CHUNK_SIZE_BYTES
                part_len = min(CHUNK_SIZE_BYTES, upload_size - offset)
                part_name = (
                    tg_base_name
                    if total_parts == 1
                    else f"{tg_base_name}.part{part_idx + 1:03d}"
                )
                meta = {
                    "id": entry.id,
                    "uid": entry.uid,
                    "path": entry.path,
                    "size": actual_size,
                    "part": part_idx + 1,
                    "parts": total_parts,
                    "sha256": sha,
                    "archive": archive_format,
                    "member": archive_member,
                }
                caption = f"{FILE_CAPTION_PREFIX} {json.dumps(meta, separators=(',', ':'))}"

                input_file = await self._parallel_upload_slice(
                    entry_id,
                    upload_source,
                    offset,
                    part_len,
                    part_name,
                    base_sent=offset,
                    memory_bytes=memory_zip_bytes,
                )
                msg = await self._with_flood_retry(
                    lambda f=input_file, c=caption: self._client.send_file(
                        self._peer,
                        file=f,
                        caption=c,
                        force_document=True,
                    )
                )
                new_msg_ids.append(int(msg.id))
        finally:
            if temp_zip is not None:
                temp_zip.unlink(missing_ok=True)

        elapsed = max(0.01, time.monotonic() - started)
        mbps = (upload_size / (1024 * 1024)) / elapsed
        updated = self.index.update_entry(
            entry_id,
            size=actual_size,
            msg_ids=new_msg_ids,
            dirty=False,
            sync_state="synced",
            sha256=sha,
            archive_format=archive_format,
            archive_member=archive_member,
            clear_archive_member=(archive_member is None),
            clear_error=True,
        )
        self._manifest_dirty = True
        self.log(
            f"[ok:w{worker_id}] {entry.uid} {entry.path} -> msg {new_msg_ids} ({mbps:.2f} MB/s)"
        )

        to_delete = self.index.filter_unreferenced_msg_ids(old_msg_ids)
        if to_delete:
            try:
                await self._with_flood_retry(
                    lambda: self._client.delete_messages(self._peer, to_delete)
                )
            except Exception as exc:
                self.log(f"[warn] old message cleanup failed for {entry.path}: {exc}")

        await self._evict_cache_if_needed(keep_entry_id=None)
        return updated

    async def _upload_folder_bundle_async(
        self,
        folder_path: str,
        items: list[tuple[str, Path]],
    ) -> list[FileEntry]:
        assert self._client is not None and self._peer is not None
        folder_entry = self.index.ensure_dirs(folder_path)
        folder_name = folder_entry.name or "folder"
        bundle_zip = self.store.cache_dir / f"bundle_{folder_entry.id}_{int(time.time())}.zip"

        prepared: list[tuple[FileEntry, str, int, str, list[int]]] = []
        old_msg_ids: list[int] = []

        def _build_bundle() -> None:
            with zipfile.ZipFile(bundle_zip, "w", compresslevel=6) as zf:
                for rel_raw, src_path in items:
                    rel = rel_raw.replace("\\", "/").strip("/")
                    if not rel or not src_path.is_file():
                        continue
                    target_path = (
                        f"/{rel}"
                        if folder_entry.path == "/"
                        else f"{folder_entry.path}/{rel}"
                    )
                    if is_ignored_system_path(target_path):
                        continue
                    parent_rel = target_path.rsplit("/", 1)[0] or "/"
                    self.index.ensure_dirs(parent_rel)
                    existing = self.index.get_by_path(target_path)
                    if existing is not None:
                        if existing.is_dir:
                            continue
                        old_msg_ids.extend(existing.msg_ids)
                        entry = existing
                    else:
                        entry = self.index.create_entry(
                            target_path,
                            is_dir=False,
                            size=0,
                            dirty=True,
                            sync_state="uploading",
                        )

                    size = src_path.stat().st_size
                    sha = compute_sha256(src_path)
                    local_cache = self.cache_path(entry.id)
                    local_cache.parent.mkdir(parents=True, exist_ok=True)
                    if src_path.resolve() != local_cache.resolve():
                        shutil.copyfile(src_path, local_cache)
                    if size > 0:
                        zf.write(src_path, arcname=rel, compress_type=_zip_compression_for(rel))
                    prepared.append((entry, rel, size, sha, list(entry.msg_ids)))

        try:
            await asyncio.to_thread(_build_bundle)
            non_empty = [p for p in prepared if p[2] > 0]
            if not non_empty:
                updated_all: list[FileEntry] = []
                for entry, rel, size, sha, _ in prepared:
                    updated_all.append(
                        self.index.update_entry(
                            entry.id,
                            size=0,
                            dirty=False,
                            sync_state="local_only",
                            sha256=sha,
                            archive_format="raw",
                            clear_archive_member=True,
                            clear_error=True,
                        )
                    )
                return updated_all

            bundle_size = bundle_zip.stat().st_size
            tracker_id = -folder_entry.id
            with self._transfer_lock:
                self._transfer_progress[tracker_id] = {
                    "uid": folder_entry.uid,
                    "path": f"{folder_entry.path} (zip bundle)",
                    "sent": 0,
                    "total": bundle_size,
                    "started_at": time.monotonic(),
                }

            started = time.monotonic()
            total_parts = max(1, (bundle_size + CHUNK_SIZE_BYTES - 1) // CHUNK_SIZE_BYTES)
            new_msg_ids: list[int] = []
            tg_zip_name = f"{folder_name}.zip"
            self.log(
                f"[up:bundle] {folder_entry.path} ({len(non_empty)} files -> {bundle_size:,} B {tg_zip_name})"
            )

            try:
                for part_idx in range(total_parts):
                    offset = part_idx * CHUNK_SIZE_BYTES
                    part_len = min(CHUNK_SIZE_BYTES, bundle_size - offset)
                    part_name = (
                        tg_zip_name
                        if total_parts == 1
                        else f"{tg_zip_name}.part{part_idx + 1:03d}"
                    )
                    meta = {
                        "bundle": True,
                        "folder": folder_entry.path,
                        "files": len(non_empty),
                        "part": part_idx + 1,
                        "parts": total_parts,
                        "archive": "bundle_zip",
                    }
                    caption = f"{FILE_CAPTION_PREFIX} {json.dumps(meta, separators=(',', ':'))}"
                    input_file = await self._parallel_upload_slice(
                        tracker_id,
                        bundle_zip,
                        offset,
                        part_len,
                        part_name,
                        base_sent=offset,
                    )
                    msg = await self._with_flood_retry(
                        lambda f=input_file, c=caption: self._client.send_file(
                            self._peer,
                            file=f,
                            caption=c,
                            force_document=True,
                        )
                    )
                    new_msg_ids.append(int(msg.id))
            finally:
                with self._transfer_lock:
                    self._transfer_progress.pop(tracker_id, None)

            elapsed = max(0.01, time.monotonic() - started)
            mbps = (bundle_size / (1024 * 1024)) / elapsed
            updated_entries: list[FileEntry] = []
            for entry, rel, size, sha, _ in prepared:
                if size == 0:
                    updated_entries.append(
                        self.index.update_entry(
                            entry.id,
                            size=0,
                            dirty=False,
                            sync_state="local_only",
                            sha256=sha,
                            archive_format="raw",
                            clear_archive_member=True,
                            clear_error=True,
                        )
                    )
                else:
                    updated_entries.append(
                        self.index.update_entry(
                            entry.id,
                            size=size,
                            msg_ids=new_msg_ids,
                            dirty=False,
                            sync_state="synced",
                            sha256=sha,
                            archive_format="bundle_zip",
                            archive_member=rel,
                            clear_error=True,
                        )
                    )
            self._manifest_dirty = True
            self.log(
                f"[ok:bundle] {folder_entry.path} ({len(non_empty)} files) -> msg {new_msg_ids} ({mbps:.2f} MB/s)"
            )

            to_delete = self.index.filter_unreferenced_msg_ids(old_msg_ids)
            if to_delete:
                try:
                    await self._with_flood_retry(
                        lambda: self._client.delete_messages(self._peer, to_delete)
                    )
                except Exception as exc:
                    self.log(f"[warn] old bundle cleanup failed: {exc}")

            await self._evict_cache_if_needed()
            return updated_entries
        finally:
            bundle_zip.unlink(missing_ok=True)

    async def _parallel_download_document(self, msg, out_fp) -> bool:
        doc = getattr(msg, "document", None)
        if doc is None or self._client is None or self._sender_pool is None:
            return False
        doc_size = int(getattr(doc, "size", 0) or 0)
        if doc_size <= 2 * 1024 * 1024:
            return False
        if int(getattr(doc, "dc_id", 0) or 0) != int(self._client.session.dc_id):
            return False

        loc = types.InputDocumentFileLocation(
            id=doc.id,
            access_hash=doc.access_hash,
            file_reference=doc.file_reference,
            thumb_size="",
        )
        chunk_size = _PART_SIZE_BYTES
        offsets = list(range(0, doc_size, chunk_size))
        concurrency = max(1, min(12, int(self.cfg.chunk_concurrency)))
        q: asyncio.Queue[int | None] = asyncio.Queue()
        for off in offsets:
            q.put_nowait(off)
        for _ in range(concurrency):
            q.put_nowait(None)

        base_pos = out_fp.tell()
        out_fp.truncate(base_pos + doc_size)
        write_lock = threading.Lock()
        aborted = False

        async def _dl_worker() -> None:
            nonlocal aborted
            while True:
                off = await q.get()
                if off is None:
                    q.task_done()
                    return
                if aborted:
                    q.task_done()
                    continue
                try:
                    req = functions.upload.GetFileRequest(
                        location=loc,
                        offset=off,
                        limit=chunk_size,
                    )
                    sender = await self._sender_pool.acquire()
                    if sender is None:
                        aborted = True
                        return
                    broken = False
                    try:
                        res = await sender.send(req)
                    except FloodWaitError as exc:
                        await asyncio.sleep(int(getattr(exc, "seconds", 5)) + 1)
                        res = await sender.send(req)
                    except (ConnectionError, OSError, asyncio.TimeoutError):
                        broken = True
                        res = await self._with_flood_retry(lambda: self._client(req))
                    except Exception:
                        aborted = True
                        return
                    finally:
                        await self._sender_pool.release(sender, broken=broken)

                    chunk = getattr(res, "bytes", b"")
                    def _write_at(pos: int, data: bytes) -> None:
                        with write_lock:
                            out_fp.seek(pos)
                            out_fp.write(data)

                    await asyncio.to_thread(_write_at, base_pos + off, chunk)
                finally:
                    q.task_done()

        workers = [asyncio.create_task(_dl_worker()) for _ in range(concurrency)]
        await asyncio.gather(*workers)
        if aborted:
            out_fp.seek(base_pos)
            out_fp.truncate(base_pos)
            return False
        out_fp.seek(base_pos + doc_size)
        return True

    async def _download_entry(self, entry_id: int) -> Path:
        lock = self._download_locks.setdefault(entry_id, asyncio.Lock())
        async with lock:
            entry = self.index.get_by_id(entry_id)
            if entry is None:
                raise FileNotFoundError(entry_id)
            local = self.cache_path(entry_id)
            if local.exists() and local.stat().st_size == entry.size:
                return local
            if not entry.msg_ids:
                raise FileNotFoundError(f"Missing Telegram messages for {entry.path}")
            assert self._client is not None and self._peer is not None

            self.log(f"[down] {entry.uid} {entry.path} ({entry.size:,} bytes)")
            tmp = local.with_suffix(".part")
            tmp.parent.mkdir(parents=True, exist_ok=True)
            msgs = await self._with_flood_retry(
                lambda: self._client.get_messages(self._peer, ids=entry.msg_ids)
            )
            if not isinstance(msgs, list):
                msgs = [msgs]
            with open(tmp, "wb") as out_fp:
                for msg in msgs:
                    if msg is None or msg.media is None:
                        raise FileNotFoundError(
                            f"Telegram message missing for {entry.path}"
                        )
                    used_fast = await self._parallel_download_document(msg, out_fp)
                    if not used_fast:
                        await self._with_flood_retry(
                            lambda m=msg: self._client.download_media(m, file=out_fp)
                        )

            if entry.archive_format in ("zip", "bundle_zip"):
                member_name = entry.archive_member or entry.name
                siblings = (
                    self.index.find_by_msg_ids(entry.msg_ids)
                    if entry.archive_format == "bundle_zip" and not self.cfg.auto_evict
                    else []
                )

                def _extract_from_zip() -> None:
                    with zipfile.ZipFile(tmp, "r") as zf:
                        target_out = local.with_suffix(".extract")
                        with zf.open(member_name, "r") as src_f, open(target_out, "wb") as dst_f:
                            shutil.copyfileobj(src_f, dst_f, length=1024 * 1024)
                        os.replace(target_out, local)

                        for sib in siblings:
                            if sib.id == entry.id or sib.size == 0 or not sib.archive_member:
                                continue
                            sib_cache = self.cache_path(sib.id)
                            if sib_cache.exists() and sib_cache.stat().st_size == sib.size:
                                continue
                            try:
                                sib_tmp = sib_cache.with_suffix(".extract")
                                with zf.open(sib.archive_member, "r") as s_src, open(sib_tmp, "wb") as s_dst:
                                    shutil.copyfileobj(s_src, s_dst, length=1024 * 1024)
                                os.replace(sib_tmp, sib_cache)
                            except KeyError:
                                pass

                try:
                    await asyncio.to_thread(_extract_from_zip)
                finally:
                    tmp.unlink(missing_ok=True)
            else:
                os.replace(tmp, local)

            self.log(f"[ok] downloaded {entry.uid} {entry.path}")
            await self._evict_cache_if_needed(keep_entry_id=entry_id)
            return local

    async def _publish_manifest(self) -> None:
        assert self._client is not None and self._peer is not None
        manifest = self.index.export_manifest()
        payload = json.dumps(manifest, separators=(",", ":")).encode("utf-8")
        buf = io.BytesIO(payload)
        buf.name = "tgdrive_manifest.json"
        old_id = self.cfg.manifest_msg_id
        msg = await self._with_flood_retry(
            lambda: self._client.send_file(
                self._peer,
                file=buf,
                file_size=len(payload),
                caption=MANIFEST_MARKER,
                force_document=True,
            )
        )
        try:
            await self._client.pin_message(self._peer, msg, notify=False)
        except Exception:
            pass
        self.cfg.manifest_msg_id = int(msg.id)
        self.store.save(self.cfg)
        if old_id and old_id != msg.id:
            try:
                await self._client.delete_messages(self._peer, [old_id])
            except Exception:
                pass

    async def _sync_from_channel_async(self) -> int:
        assert self._client is not None and self._peer is not None
        manifest_msg = None
        async for msg in self._client.iter_messages(
            self._peer, filter=InputMessagesFilterPinned(), limit=20
        ):
            if msg.message and msg.message.strip().startswith(MANIFEST_MARKER) and msg.media:
                manifest_msg = msg
                break
        if manifest_msg is None:
            async for msg in self._client.iter_messages(self._peer, limit=50):
                if msg.message and msg.message.strip().startswith(MANIFEST_MARKER) and msg.media:
                    manifest_msg = msg
                    break
        if manifest_msg is not None:
            raw = await self._client.download_media(manifest_msg, file=bytes)
            manifest = json.loads(raw.decode("utf-8"))
            self.cfg.manifest_msg_id = int(manifest_msg.id)
            self.store.save(self.cfg)
            return self.index.import_manifest(manifest)

        grouped: dict[str, list[tuple[int, dict]]] = {}
        async for msg in self._client.iter_messages(self._peer, reverse=True):
            text = (msg.message or "").strip()
            if not text.startswith(FILE_CAPTION_PREFIX) or not msg.media:
                continue
            try:
                meta = json.loads(text[len(FILE_CAPTION_PREFIX) :].strip())
                path = str(meta["path"])
                grouped.setdefault(path, []).append((int(msg.id), meta))
            except Exception:
                continue

        entries = []
        for path, parts in grouped.items():
            parts.sort(key=lambda x: int(x[1].get("part", 1)))
            last_meta = parts[-1][1]
            entries.append(
                {
                    "path": path,
                    "is_dir": False,
                    "size": int(last_meta.get("size", 0)),
                    "msg_ids": [p[0] for p in parts],
                    "sha256": last_meta.get("sha256"),
                    "archive_format": last_meta.get("archive", "raw"),
                    "archive_member": last_meta.get("member"),
                }
            )
        return self.index.import_manifest({"entries": entries})

    def evict_entry_sync(self, entry_id: int) -> None:
        if not self.cfg.auto_evict and self.cfg.cache_max_mb > 0:
            return
        with self._cache_ref_lock:
            if self._open_cache_handles.get(entry_id, 0) > 0:
                return
        entry = self.index.get_by_id(entry_id)
        if entry is None or entry.dirty or entry.sync_state in ("pending", "uploading", "local_only"):
            return
        self.cache_path(entry_id).unlink(missing_ok=True)

    async def _evict_cache_if_needed(self, *, keep_entry_id: int | None = None) -> None:
        max_bytes = 0 if self.cfg.auto_evict else max(0, int(self.cfg.cache_max_mb)) * 1024 * 1024
        files: list[tuple[float, int, int, Path]] = []
        total = 0
        for p in self.store.cache_dir.glob("*.bin"):
            try:
                st = p.stat()
                eid = int(p.stem)
            except Exception:
                continue
            total += st.st_size
            files.append((st.st_atime, st.st_size, eid, p))

        if total <= max_bytes:
            return

        files.sort(key=lambda item: item[0])
        for _, sz, eid, p in files:
            if total <= max_bytes:
                break
            if eid == keep_entry_id:
                continue
            with self._cache_ref_lock:
                if self._open_cache_handles.get(eid, 0) > 0:
                    continue
            entry = self.index.get_by_id(eid)
            if entry is not None and (
                entry.dirty or entry.sync_state in ("pending", "uploading", "local_only")
            ):
                continue
            try:
                p.unlink(missing_ok=True)
                total -= sz
            except OSError:
                pass
