from __future__ import annotations

import hashlib
import shutil
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from tgdrive.config import AppConfig, ConfigStore
from tgdrive.fast_crypto import install_fast_aes_ige
from tgdrive.index import DriveIndex, FileEntry, is_ignored_system_path, normalize_path
from tgdrive.telegram_backend import TelegramDriveService, is_valid_api_id

@dataclass
class LogLine:
    id: int
    ts: str
    message: str

class DriveController:

    def __init__(self, store: ConfigStore | None = None) -> None:
        self.store = store or ConfigStore()
        self.index = DriveIndex(self.store.index_path)
        self._lock = threading.RLock()
        self._log_lock = threading.Lock()

        self._logs: deque[LogLine] = deque(maxlen=250)
        self._log_seq = 0

        self.tg: TelegramDriveService | None = None
        self._host = None
        self._mounted_drive: str | None = None
        self._tg_error: str | None = None
        self._closed = False

    def log(self, message: str) -> None:
        with self._log_lock:
            self._log_seq += 1
            line = LogLine(
                id=self._log_seq,
                ts=time.strftime("%H:%M:%S"),
                message=message,
            )
            self._logs.append(line)

    def get_logs(self, since_id: int = 0) -> list[dict]:
        with self._log_lock:
            return [
                {"id": item.id, "ts": item.ts, "message": item.message}
                for item in self._logs
                if item.id > since_id
            ]

    def is_telegram_configured(self) -> bool:
        cfg = self.store.load()
        return (
            is_valid_api_id(cfg.api_id)
            and bool(cfg.api_hash)
            and self.store.session_path.with_suffix(".session").exists()
        )

    def start_telegram(self) -> None:
        with self._lock:
            if self.tg is not None:
                return
            if not self.is_telegram_configured():
                self._tg_error = "Telegram login not completed. Run `python -m tgdrive login`."
                raise RuntimeError(self._tg_error)
            svc = TelegramDriveService(self.store, self.index, log=self.log)
            try:
                svc.start()
            except Exception as exc:
                self._tg_error = str(exc)
                raise
            self.tg = svc
            self._tg_error = None
            self.log(
                f"Connected to Telegram channel '{svc.cfg.channel_title}' (id={svc.cfg.channel_id})"
            )

    def mount(self, drive_letter: str | None = None) -> str:
        with self._lock:
            if self._host is not None and self._mounted_drive:
                return self._mounted_drive
            if self.tg is None and self.is_telegram_configured():
                self.start_telegram()

            cfg = self.store.load()
            if drive_letter:
                cfg.drive_letter = drive_letter
                self.store.save(cfg)
            target = cfg.normalized_drive()

            from tgdrive.winfsp_drive import mount_drive

            host, _ = mount_drive(
                self.index,
                self.tg,
                drive_letter=target,
                cache_dir=self.store.cache_dir,
                volume_label=cfg.channel_title,
                log=self.log,
            )
            self._host = host
            self._mounted_drive = target
            self.log(f"Mounted TG Drive at {target}\\")
            return target

    def unmount(self) -> None:
        with self._lock:
            host = self._host
            drive = self._mounted_drive
            self._host = None
            self._mounted_drive = None
        if host is not None:
            try:
                host.Unmount()
            finally:
                host.Dispose()
            if drive:
                self.log(f"Unmounted {drive}\\")

    def shutdown(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self.unmount()
        if self.tg is not None:
            self.tg.stop(flush_timeout=60.0)
            self.tg = None
        self.index.close()

    def cache_usage_bytes(self) -> int:
        total = 0
        for p in self.store.cache_dir.glob("*.bin"):
            try:
                total += p.stat().st_size
            except OSError:
                pass
        return total

    def clear_synced_cache(self) -> dict[str, int]:
        removed = 0
        freed = 0
        active_ids: set[int] = set()
        if self.tg is not None:
            active_ids = set(self.tg._active_uploads) | set(self.tg._queued_uploads)

        for p in self.store.cache_dir.iterdir():
            if not p.is_file():
                continue
            name = p.name
            if name.endswith(".bin"):
                try:
                    entry_id = int(p.stem)
                except ValueError:
                    continue
                if entry_id in active_ids:
                    continue
                entry = self.index.get_by_id(entry_id)
                if entry is not None and (
                    entry.dirty or entry.sync_state in ("pending", "uploading", "local_only")
                ):
                    continue
                if self.tg is not None:
                    with self.tg._cache_ref_lock:
                        if self.tg._open_cache_handles.get(entry_id, 0) > 0:
                            continue
            elif name.endswith((".upload.zip", ".part", ".extract")):
                prefix = name.split(".", 1)[0]
                if prefix.isdigit() and int(prefix) in active_ids:
                    continue
            else:
                continue

            try:
                sz = p.stat().st_size
                p.unlink(missing_ok=True)
                removed += 1
                freed += sz
            except OSError:
                pass
        if removed:
            self.log(f"Cleared {removed} cached/temp file(s) ({freed:,} bytes)")
        return {"removed": removed, "freed_bytes": freed}

    def status_snapshot(self) -> dict:
        cfg = self.store.load()
        stats = self.index.get_stats()
        masked_hash = ""
        if cfg.api_hash:
            masked_hash = f"••••••••{cfg.api_hash[-4:]}" if len(cfg.api_hash) >= 4 else "••••"
        active_transfers = self.tg.get_active_transfers() if self.tg is not None else []
        crypto_backend = (
            self.tg.crypto_backend if self.tg is not None else install_fast_aes_ige()
        )
        return {
            "telegram_connected": self.tg is not None,
            "telegram_configured": self.is_telegram_configured(),
            "telegram_error": self._tg_error,
            "mounted": self._host is not None,
            "mounted_drive": self._mounted_drive,
            "drive_letter": cfg.normalized_drive(),
            "channel_title": cfg.channel_title,
            "channel_id": cfg.channel_id,
            "api_id": cfg.api_id,
            "api_hash_masked": masked_hash,
            "cache_max_mb": cfg.cache_max_mb,
            "auto_evict": cfg.auto_evict,
            "cache_dir": str(self.store.cache_dir),
            "cache_used_bytes": self.cache_usage_bytes(),
            "upload_workers": cfg.upload_workers,
            "chunk_concurrency": cfg.chunk_concurrency,
            "zip_files": cfg.zip_files,
            "crypto_backend": crypto_backend,
            "active_transfers": active_transfers,
            "stats": stats,
        }

    def evict_entry(self, entry_id: int) -> None:
        if self.tg is not None:
            self.tg.evict_entry_sync(entry_id)
            return
        cfg = self.store.load()
        if not cfg.auto_evict and cfg.cache_max_mb > 0:
            return
        entry = self.index.get_by_id(entry_id)
        if entry is None or entry.dirty or entry.sync_state in ("pending", "uploading", "local_only"):
            return
        (self.store.cache_dir / f"{entry_id}.bin").unlink(missing_ok=True)

    def update_settings(
        self,
        *,
        drive_letter: str | None = None,
        channel_title: str | None = None,
        cache_max_mb: int | None = None,
        auto_evict: bool | None = None,
        cache_dir: str | None = None,
        upload_workers: int | None = None,
        chunk_concurrency: int | None = None,
        zip_files: bool | None = None,
    ) -> AppConfig:
        cfg = self.store.load()
        if drive_letter is not None and drive_letter.strip():
            cfg.drive_letter = drive_letter.strip()
        if channel_title is not None and channel_title.strip():
            cfg.channel_title = channel_title.strip()[:64]
        if cache_max_mb is not None:
            cfg.cache_max_mb = max(0, int(cache_max_mb))
        if auto_evict is not None:
            cfg.auto_evict = bool(auto_evict)
        if cache_dir is not None:
            cleaned_dir = cache_dir.strip()
            cfg.cache_dir = cleaned_dir or None
            self.store.set_cache_dir(cfg.cache_dir)
        if upload_workers is not None:
            cfg.upload_workers = max(1, min(12, int(upload_workers)))
        if chunk_concurrency is not None:
            cfg.chunk_concurrency = max(1, min(16, int(chunk_concurrency)))
        if zip_files is not None:
            cfg.zip_files = bool(zip_files)
        self.store.save(cfg)
        if self.tg is not None:
            self.tg.cfg = cfg
        self.log("Updated TG Drive settings")
        return cfg

    def save_uploaded_file(self, remote_dir: str, filename: str, src_stream) -> FileEntry:
        clean_name = Path(filename).name.strip()
        if not clean_name or clean_name in (".", ".."):
            raise ValueError("Invalid filename")
        parent_norm = normalize_path(remote_dir or "/")
        parent = self.index.ensure_dirs(parent_norm)
        target_path = f"/{clean_name}" if parent.path == "/" else f"{parent.path}/{clean_name}"

        existing = self.index.get_by_path(target_path)
        if existing is not None:
            if existing.is_dir:
                raise IsADirectoryError(target_path)
            entry = existing
        else:
            entry = self.index.create_entry(
                target_path,
                is_dir=False,
                size=0,
                dirty=True,
                sync_state="pending",
            )

        local = self.store.cache_dir / f"{entry.id}.bin"
        local.parent.mkdir(parents=True, exist_ok=True)
        hasher = hashlib.sha256()
        size = 0
        with open(local, "wb") as out_fp:
            while True:
                chunk = src_stream.read(1024 * 1024)
                if not chunk:
                    break
                out_fp.write(chunk)
                hasher.update(chunk)
                size += len(chunk)
        sha = hasher.hexdigest()

        if is_ignored_system_path(entry.path) or size == 0:
            updated = self.index.update_entry(
                entry.id,
                size=size,
                dirty=False,
                sync_state="local_only",
                sha256=sha,
                clear_error=True,
            )
        else:
            updated = self.index.update_entry(
                entry.id,
                size=size,
                dirty=True,
                sync_state="pending",
                sha256=sha,
                clear_error=True,
            )
            if self.tg is not None:
                self.tg.enqueue_upload(entry.id)
        return updated

    def prepare_download(self, remote_path: str) -> tuple[FileEntry, Path]:
        entry = self.index.get_by_path(remote_path)
        if entry is None or entry.is_dir:
            raise FileNotFoundError(remote_path)
        if self.tg is not None:
            local = self.tg.ensure_cached(entry.id)
        else:
            local = self.store.cache_dir / f"{entry.id}.bin"
            if entry.size == 0 and not local.exists():
                local.write_bytes(b"")
            elif not local.exists():
                raise RuntimeError("Telegram backend is not connected to download remote file.")
        return entry, local

    def delete_path(self, remote_path: str, *, recursive: bool = False) -> int:
        norm = normalize_path(remote_path)
        entry = self.index.get_by_path(norm)
        if entry is None:
            raise FileNotFoundError(norm)

        deleted_count = 0
        if entry.is_dir:
            children = self.index.list_dir(entry.path)
            if children and not recursive:
                raise ValueError("Directory is not empty")
            for child in children:
                deleted_count += self.delete_path(child.path, recursive=True)

        msg_ids = self.index.delete_entry(entry.path)
        (self.store.cache_dir / f"{entry.id}.bin").unlink(missing_ok=True)
        if self.tg is not None:
            to_delete = self.index.filter_unreferenced_msg_ids(msg_ids)
            if to_delete:
                self.tg.enqueue_delete(to_delete)
            if not is_ignored_system_path(entry.path):
                self.tg.mark_manifest_dirty()
        self.log(f"Deleted {entry.path}")
        return deleted_count + 1

    def save_folder_bundle(self, target_folder: str, files: list[tuple[str, object]]) -> list[FileEntry]:
        folder_norm = normalize_path(target_folder or "/")
        folder_entry = self.index.ensure_dirs(folder_norm)

        if self.tg is not None:
            with tempfile.TemporaryDirectory(dir=str(self.store.cache_dir)) as tmp_dir:
                tmp_root = Path(tmp_dir)
                staged_items: list[tuple[str, Path]] = []
                for rel_raw, stream in files:
                    rel = rel_raw.replace("\\", "/").strip("/")
                    if not rel:
                        continue
                    safe_parts = [p for p in rel.split("/") if p and p not in (".", "..")]
                    if not safe_parts:
                        continue
                    clean_rel = "/".join(safe_parts)
                    dest = tmp_root.joinpath(*safe_parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with open(dest, "wb") as fp:
                        shutil.copyfileobj(stream, fp, length=1024 * 1024)
                    staged_items.append((clean_rel, dest))
                if not staged_items:
                    return []
                return self.tg.upload_folder_bundle(folder_entry.path, staged_items)

        created: list[FileEntry] = []
        for rel_raw, stream in files:
            rel = rel_raw.replace("\\", "/").strip("/")
            safe_parts = [p for p in rel.split("/") if p and p not in (".", "..")]
            if not safe_parts:
                continue
            sub_dir = (
                folder_entry.path
                if len(safe_parts) == 1
                else (
                    f"/{'/'.join(safe_parts[:-1])}"
                    if folder_entry.path == "/"
                    else f"{folder_entry.path}/{'/'.join(safe_parts[:-1])}"
                )
            )
            created.append(self.save_uploaded_file(sub_dir, safe_parts[-1], stream))
        return created

    def pack_existing_folder(self, remote_folder: str) -> list[FileEntry]:
        folder_norm = normalize_path(remote_folder)
        if folder_norm == "/":
            raise ValueError("Cannot pack root directory as a single bundle")
        folder_entry = self.index.get_by_path(folder_norm)
        if folder_entry is None or not folder_entry.is_dir:
            raise FileNotFoundError(folder_norm)

        items: list[tuple[str, Path]] = []

        def _walk(cur_path: str) -> None:
            for child in self.index.list_dir(cur_path):
                if child.is_dir:
                    _walk(child.path)
                elif not is_ignored_system_path(child.path):
                    rel = child.path[len(folder_entry.path) :].lstrip("/")
                    if self.tg is not None:
                        local = self.tg.ensure_cached(child.id)
                    else:
                        local = self.store.cache_dir / f"{child.id}.bin"
                        if not local.exists():
                            raise FileNotFoundError(child.path)
                    items.append((rel, local))

        _walk(folder_entry.path)
        if not items:
            return []
        if self.tg is not None:
            return self.tg.upload_folder_bundle(folder_entry.path, items)
        return []

    def retry_upload(self, entry_id: int) -> FileEntry:
        entry = self.index.get_by_id(entry_id)
        if entry is None or entry.is_dir:
            raise FileNotFoundError(entry_id)
        local = self.store.cache_dir / f"{entry.id}.bin"
        if not local.exists():
            raise FileNotFoundError(f"Local cached file missing for {entry.path}")
        updated = self.index.update_entry(
            entry.id,
            dirty=True,
            sync_state="pending",
            clear_error=True,
        )
        if self.tg is not None:
            self.tg.enqueue_upload(entry.id)
        return updated

    def sync_channel(self) -> int:
        if self.tg is None:
            raise RuntimeError("Telegram backend is not connected")
        count = self.tg.sync_from_channel()
        self.log(f"Synced {count} entry(s) from channel")
        return count
