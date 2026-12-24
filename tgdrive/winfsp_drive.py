from __future__ import annotations

import ctypes
import os
import threading
import zlib
from pathlib import Path
from typing import BinaryIO

import clr

from tgdrive.config import WINFSP_MSIL_DLL
from tgdrive.index import (
    DirectoryNotEmptyError,
    DriveIndex,
    EntryAlreadyExistsError,
    EntryNotFoundError,
    FileEntry,
    NotADirectoryError_,
    is_ignored_system_path,
    normalize_path,
    now_filetime,
)
from tgdrive.telegram_backend import TelegramDriveService

if not WINFSP_MSIL_DLL.exists():
    raise RuntimeError(
        f"WinFsp .NET assembly not found at {WINFSP_MSIL_DLL}. "
        "Please install WinFsp from https://winfsp.dev/rel/ or set TGDRIVE_WINFSP_DLL."
    )

clr.AddReference(str(WINFSP_MSIL_DLL))
import System
from Fsp import FileSystemBase, FileSystemHost
from Fsp.Interop import FileInfo, VolumeInfo
from System.Security.AccessControl import RawSecurityDescriptor

def _build_default_sd_bytes() -> System.Array[System.Byte]:
    rsd = RawSecurityDescriptor("O:WDG:WDD:(A;;FA;;;WD)")
    arr = System.Array.CreateInstance(System.Byte, rsd.BinaryLength)
    rsd.GetBinaryForm(arr, 0)
    return arr

_DEFAULT_SD_BYTES = _build_default_sd_bytes()

_VIRTUAL_TOTAL_BYTES = 1024 * 1024 * 1024 * 1024
_FILE_ATTRIBUTE_DIRECTORY = 0x10
_FILE_ATTRIBUTE_ARCHIVE = 0x20
_FILE_ATTRIBUTE_NORMAL = 0x80

def _entry_to_file_info(entry: FileEntry) -> FileInfo:
    info = FileInfo()
    info.FileAttributes = (
        entry.attributes
        if entry.attributes
        else (_FILE_ATTRIBUTE_DIRECTORY if entry.is_dir else _FILE_ATTRIBUTE_ARCHIVE)
    )
    info.FileSize = 0 if entry.is_dir else entry.size
    info.AllocationSize = entry.allocation_size
    info.CreationTime = entry.ctime
    info.LastAccessTime = entry.atime
    info.LastWriteTime = entry.mtime
    info.ChangeTime = entry.mtime
    info.IndexNumber = entry.id
    return info

class _OpenHandle:

    def __init__(self, entry_id: int, is_dir: bool) -> None:
        self.entry_id = entry_id
        self.is_dir = is_dir
        self.lock = threading.Lock()
        self.fp: BinaryIO | None = None
        self.dirty = False
        self.delete_marked = False
        self.dir_snapshot: list[tuple[str, FileInfo]] | None = None

    def close_fp(self) -> None:
        if self.fp is not None:
            try:
                self.fp.flush()
            except Exception:
                pass
            try:
                self.fp.close()
            except Exception:
                pass
            self.fp = None

class TgWinFspFileSystem(FileSystemBase):

    __namespace__ = "TgDrive.WinFsp"

    def __init__(
        self,
        index: DriveIndex,
        tg: TelegramDriveService | None,
        *,
        cache_dir: Path,
        volume_label: str = "TG Drive",
        log=None,
    ) -> None:
        super().__init__()
        self.index = index
        self.tg = tg
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.volume_label = volume_label[:32] or "TG Drive"
        self.log = log or (lambda msg: None)
        self._handles_lock = threading.Lock()
        self._open_count: dict[int, int] = {}

    def _cache_path(self, entry_id: int) -> Path:
        if self.tg is not None:
            return self.tg.cache_path(entry_id)
        return self.cache_dir / f"{entry_id}.bin"

    def _ensure_local_cache(self, entry: FileEntry, *, for_write: bool) -> Path:
        local = self._cache_path(entry.id)
        local.parent.mkdir(parents=True, exist_ok=True)
        if entry.size == 0:
            if not local.exists():
                local.write_bytes(b"")
            return local
        if local.exists() and local.stat().st_size == entry.size:
            return local
        if entry.msg_ids and self.tg is not None:
            return self.tg.ensure_cached(entry.id)
        if not local.exists():
            if for_write:
                with open(local, "wb") as fp:
                    if entry.size > 0:
                        fp.truncate(entry.size)
                return local
            raise FileNotFoundError(f"Cached file missing for {entry.path}")
        return local

    def _open_rw_fp(self, handle: _OpenHandle, entry: FileEntry, *, for_write: bool) -> BinaryIO:
        if handle.fp is not None:
            return handle.fp
        local = self._ensure_local_cache(entry, for_write=for_write)
        mode = "r+b" if for_write else "rb"
        handle.fp = open(local, mode)
        return handle.fp

    def _retain(self, entry_id: int) -> None:
        with self._handles_lock:
            self._open_count[entry_id] = self._open_count.get(entry_id, 0) + 1
        if self.tg is not None:
            self.tg.retain_cache(entry_id)

    def _release(self, entry_id: int) -> None:
        with self._handles_lock:
            c = self._open_count.get(entry_id, 0)
            if c <= 1:
                self._open_count.pop(entry_id, None)
            else:
                self._open_count[entry_id] = c - 1
        if self.tg is not None:
            self.tg.release_cache(entry_id)

    def ExceptionHandler(self, ex):
        self.log(f"[fs-error] {ex}")
        return FileSystemBase.STATUS_UNEXPECTED_IO_ERROR

    def Init(self, host):
        host.SectorSize = 4096
        host.SectorsPerAllocationUnit = 1
        host.MaxComponentLength = 255
        host.FileSystemName = "TGDrive"
        host.CaseSensitiveSearch = False
        host.CasePreservedNames = True
        host.UnicodeOnDisk = True
        host.PersistentAcls = False
        host.FileInfoTimeout = 1000
        host.DirInfoTimeout = 1000
        host.VolumeInfoTimeout = 1000
        host.VolumeCreationTime = now_filetime()
        host.VolumeSerialNumber = zlib.crc32(self.volume_label.encode("utf-8"))
        return FileSystemBase.STATUS_SUCCESS

    def GetVolumeInfo(self, vol_info):
        stats = self.index.get_stats()
        used = stats["total_bytes"]
        total = max(_VIRTUAL_TOTAL_BYTES, used + 64 * 1024**3)
        vol_info.TotalSize = total
        vol_info.FreeSize = max(0, total - used)
        vol_info.SetVolumeLabel(self.volume_label)
        return (FileSystemBase.STATUS_SUCCESS, vol_info)

    def SetVolumeLabel(self, volume_label, vol_info):
        self.volume_label = (volume_label or "TG Drive")[:32]
        return self.GetVolumeInfo(vol_info)

    def GetSecurityByName(self, file_name, file_attributes, security_descriptor):
        entry = self.index.get_by_path(file_name)
        if entry is None:
            return (FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND, 0, security_descriptor)
        sd = _DEFAULT_SD_BYTES if security_descriptor is not None else None
        return (FileSystemBase.STATUS_SUCCESS, entry.attributes, sd)

    def GetSecurity(self, file_node, file_desc, security_descriptor):
        return (FileSystemBase.STATUS_SUCCESS, _DEFAULT_SD_BYTES)

    def SetSecurity(self, file_node, file_desc, sections, security_descriptor):
        return FileSystemBase.STATUS_SUCCESS

    def Create(
        self,
        file_name,
        create_options,
        granted_access,
        file_attributes,
        security_descriptor,
        allocation_size,
        file_node,
        file_desc,
        file_info,
        normalized_name,
    ):
        is_dir = bool(create_options & FileSystemBase.FILE_DIRECTORY_FILE)
        attrs = file_attributes or (
            _FILE_ATTRIBUTE_DIRECTORY if is_dir else _FILE_ATTRIBUTE_ARCHIVE
        )
        if is_dir:
            attrs |= _FILE_ATTRIBUTE_DIRECTORY
        else:
            attrs &= ~_FILE_ATTRIBUTE_DIRECTORY
            if attrs == 0:
                attrs = _FILE_ATTRIBUTE_ARCHIVE

        try:
            entry = self.index.create_entry(
                file_name,
                is_dir=is_dir,
                size=0,
                attributes=int(attrs),
                dirty=(not is_dir),
                sync_state="synced" if is_dir else "local_only",
            )
        except EntryAlreadyExistsError:
            return (
                FileSystemBase.STATUS_OBJECT_NAME_COLLISION,
                None,
                None,
                FileInfo(),
                None,
            )
        except EntryNotFoundError:
            return (
                FileSystemBase.STATUS_OBJECT_PATH_NOT_FOUND,
                None,
                None,
                FileInfo(),
                None,
            )
        except NotADirectoryError_:
            return (
                FileSystemBase.STATUS_NOT_A_DIRECTORY,
                None,
                None,
                FileInfo(),
                None,
            )

        if not is_dir:
            local = self._cache_path(entry.id)
            local.parent.mkdir(parents=True, exist_ok=True)
            with open(local, "wb") as fp:
                if allocation_size and allocation_size > 0:
                    pass
        elif self.tg is not None and not is_ignored_system_path(entry.path):
            self.tg.mark_manifest_dirty()

        handle = _OpenHandle(entry.id, is_dir=is_dir)
        handle.dirty = not is_dir
        self._retain(entry.id)
        return (
            FileSystemBase.STATUS_SUCCESS,
            entry.id,
            handle,
            _entry_to_file_info(entry),
            entry.win_path,
        )

    def Open(
        self,
        file_name,
        create_options,
        granted_access,
        file_node,
        file_desc,
        file_info,
        normalized_name,
    ):
        entry = self.index.get_by_path(file_name)
        if entry is None:
            return (
                FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND,
                None,
                None,
                FileInfo(),
                None,
            )
        if (create_options & FileSystemBase.FILE_DIRECTORY_FILE) and not entry.is_dir:
            return (
                FileSystemBase.STATUS_NOT_A_DIRECTORY,
                None,
                None,
                FileInfo(),
                None,
            )
        if (create_options & FileSystemBase.FILE_NON_DIRECTORY_FILE) and entry.is_dir:
            return (
                FileSystemBase.STATUS_FILE_IS_A_DIRECTORY,
                None,
                None,
                FileInfo(),
                None,
            )

        handle = _OpenHandle(entry.id, is_dir=entry.is_dir)
        self._retain(entry.id)
        return (
            FileSystemBase.STATUS_SUCCESS,
            entry.id,
            handle,
            _entry_to_file_info(entry),
            entry.win_path,
        )

    def Overwrite(
        self,
        file_node,
        file_desc,
        file_attributes,
        replace_file_attributes,
        allocation_size,
        file_info,
    ):
        handle: _OpenHandle = file_desc
        entry = self.index.get_by_id(handle.entry_id)
        if entry is None:
            return (FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND, FileInfo())
        if entry.is_dir:
            return (FileSystemBase.STATUS_FILE_IS_A_DIRECTORY, FileInfo())

        with handle.lock:
            handle.close_fp()
            local = self._cache_path(entry.id)
            local.parent.mkdir(parents=True, exist_ok=True)
            with open(local, "wb"):
                pass
            new_attrs = (
                int(file_attributes)
                if replace_file_attributes
                else (entry.attributes | int(file_attributes))
            ) & ~_FILE_ATTRIBUTE_DIRECTORY
            if new_attrs == 0:
                new_attrs = _FILE_ATTRIBUTE_ARCHIVE
            ft = now_filetime()
            entry = self.index.update_entry(
                entry.id,
                size=0,
                attributes=new_attrs,
                mtime=ft,
                atime=ft,
                dirty=True,
                sync_state="local_only",
            )
            handle.dirty = True
            return (FileSystemBase.STATUS_SUCCESS, _entry_to_file_info(entry))

    def Read(self, file_node, file_desc, buffer, offset, length, bytes_transferred):
        handle: _OpenHandle = file_desc
        entry = self.index.get_by_id(handle.entry_id)
        if entry is None:
            return (FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND, 0)
        if entry.is_dir:
            return (FileSystemBase.STATUS_FILE_IS_A_DIRECTORY, 0)
        if offset >= entry.size:
            return (FileSystemBase.STATUS_END_OF_FILE, 0)
        if length == 0:
            return (FileSystemBase.STATUS_SUCCESS, 0)

        with handle.lock:
            try:
                fp = self._open_rw_fp(handle, entry, for_write=False)
            except FileNotFoundError:
                return (FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND, 0)
            except Exception as exc:
                self.log(f"[read-err] {entry.path}: {exc}")
                return (FileSystemBase.STATUS_UNEXPECTED_IO_ERROR, 0)
            fp.seek(int(offset))
            data = fp.read(int(length))

        if not data:
            return (FileSystemBase.STATUS_END_OF_FILE, 0)
        ctypes.memmove(buffer.ToInt64(), data, len(data))
        return (FileSystemBase.STATUS_SUCCESS, len(data))

    def Write(
        self,
        file_node,
        file_desc,
        buffer,
        offset,
        length,
        write_to_end_of_file,
        constrained_io,
        bytes_transferred,
        file_info,
    ):
        handle: _OpenHandle = file_desc
        entry = self.index.get_by_id(handle.entry_id)
        if entry is None:
            return (FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND, 0, FileInfo())
        if entry.is_dir:
            return (FileSystemBase.STATUS_FILE_IS_A_DIRECTORY, 0, FileInfo())

        with handle.lock:
            try:
                fp = self._open_rw_fp(handle, entry, for_write=True)
            except Exception as exc:
                self.log(f"[write-err] {entry.path}: {exc}")
                return (FileSystemBase.STATUS_UNEXPECTED_IO_ERROR, 0, FileInfo())

            fp.seek(0, os.SEEK_END)
            cur_size = fp.tell()
            pos = cur_size if write_to_end_of_file else int(offset)

            if constrained_io:
                if pos >= cur_size:
                    return (FileSystemBase.STATUS_SUCCESS, 0, _entry_to_file_info(entry))
                write_len = min(int(length), cur_size - pos)
            else:
                write_len = int(length)

            if write_len > 0:
                payload = ctypes.string_at(buffer.ToInt64(), write_len)
                fp.seek(pos)
                fp.write(payload)
                fp.flush()
            else:
                payload = b""

            fp.seek(0, os.SEEK_END)
            new_size = fp.tell()
            ft = now_filetime()
            entry = self.index.update_entry(
                entry.id,
                size=new_size,
                mtime=ft,
                atime=ft,
                dirty=True,
                sync_state="local_only" if new_size == 0 else "pending",
            )
            handle.dirty = True
            return (
                FileSystemBase.STATUS_SUCCESS,
                len(payload),
                _entry_to_file_info(entry),
            )

    def Flush(self, file_node, file_desc, file_info):
        if file_desc is None:
            return (FileSystemBase.STATUS_SUCCESS, FileInfo())
        handle: _OpenHandle = file_desc
        with handle.lock:
            if handle.fp is not None:
                handle.fp.flush()
        entry = self.index.get_by_id(handle.entry_id)
        info = _entry_to_file_info(entry) if entry is not None else FileInfo()
        return (FileSystemBase.STATUS_SUCCESS, info)

    def GetFileInfo(self, file_node, file_desc, file_info):
        handle: _OpenHandle = file_desc
        entry = self.index.get_by_id(handle.entry_id)
        if entry is None:
            return (FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND, FileInfo())
        return (FileSystemBase.STATUS_SUCCESS, _entry_to_file_info(entry))

    def SetBasicInfo(
        self,
        file_node,
        file_desc,
        file_attributes,
        creation_time,
        last_access_time,
        last_write_time,
        change_time,
        file_info,
    ):
        handle: _OpenHandle = file_desc
        entry = self.index.get_by_id(handle.entry_id)
        if entry is None:
            return (FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND, FileInfo())

        attrs = None
        if int(file_attributes) != 0xFFFFFFFF and int(file_attributes) != -1:
            attrs = int(file_attributes)
            if entry.is_dir:
                attrs |= _FILE_ATTRIBUTE_DIRECTORY
            else:
                attrs &= ~_FILE_ATTRIBUTE_DIRECTORY
                if attrs == 0:
                    attrs = _FILE_ATTRIBUTE_NORMAL

        updated = self.index.update_entry(
            entry.id,
            attributes=attrs,
            ctime=int(creation_time) if creation_time else None,
            atime=int(last_access_time) if last_access_time else None,
            mtime=int(last_write_time) if last_write_time else None,
        )
        return (FileSystemBase.STATUS_SUCCESS, _entry_to_file_info(updated))

    def SetFileSize(
        self,
        file_node,
        file_desc,
        new_size,
        set_allocation_size,
        file_info,
    ):
        handle: _OpenHandle = file_desc
        entry = self.index.get_by_id(handle.entry_id)
        if entry is None:
            return (FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND, FileInfo())
        if entry.is_dir:
            return (FileSystemBase.STATUS_FILE_IS_A_DIRECTORY, FileInfo())

        target_size = int(new_size)
        with handle.lock:
            if set_allocation_size:
                if target_size >= entry.size:
                    return (FileSystemBase.STATUS_SUCCESS, _entry_to_file_info(entry))
            fp = self._open_rw_fp(handle, entry, for_write=True)
            fp.truncate(target_size)
            fp.flush()
            ft = now_filetime()
            entry = self.index.update_entry(
                entry.id,
                size=target_size,
                mtime=ft,
                dirty=True,
                sync_state="local_only" if target_size == 0 else "pending",
            )
            handle.dirty = True
            return (FileSystemBase.STATUS_SUCCESS, _entry_to_file_info(entry))

    def CanDelete(self, file_node, file_desc, file_name):
        entry = self.index.get_by_path(file_name)
        if entry is None:
            return FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND
        if entry.is_dir and self.index.list_dir(entry.path):
            return FileSystemBase.STATUS_DIRECTORY_NOT_EMPTY
        return FileSystemBase.STATUS_SUCCESS

    def SetDelete(self, file_node, file_desc, file_name, delete_file):
        handle: _OpenHandle = file_desc
        if delete_file:
            entry = self.index.get_by_path(file_name)
            if entry is None:
                return FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND
            if entry.is_dir and self.index.list_dir(entry.path):
                return FileSystemBase.STATUS_DIRECTORY_NOT_EMPTY
        handle.delete_marked = bool(delete_file)
        return FileSystemBase.STATUS_SUCCESS

    def Rename(self, file_node, file_desc, file_name, new_file_name, replace_if_exists):
        try:
            updated, replaced_msg_ids = self.index.rename_entry(
                file_name,
                new_file_name,
                replace=bool(replace_if_exists),
            )
        except EntryNotFoundError:
            return FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND
        except EntryAlreadyExistsError:
            return FileSystemBase.STATUS_OBJECT_NAME_COLLISION
        except NotADirectoryError_:
            return FileSystemBase.STATUS_NOT_A_DIRECTORY
        except ValueError:
            return FileSystemBase.STATUS_INVALID_PARAMETER

        if self.tg is not None:
            if replaced_msg_ids:
                to_delete = self.index.filter_unreferenced_msg_ids(replaced_msg_ids)
                if to_delete:
                    self.tg.enqueue_delete(to_delete)
            if not is_ignored_system_path(updated.path):
                self.tg.mark_manifest_dirty()
        return FileSystemBase.STATUS_SUCCESS

    def Cleanup(self, file_node, file_desc, file_name, flags):
        handle: _OpenHandle = file_desc
        with handle.lock:
            handle.close_fp()

        if flags & FileSystemBase.CleanupDelete:
            entry = self.index.get_by_id(handle.entry_id)
            target_path = file_name or (entry.path if entry else None)
            if target_path and normalize_path(target_path) != "/":
                try:
                    msg_ids = self.index.delete_entry(target_path)
                    self._cache_path(handle.entry_id).unlink(missing_ok=True)
                    if self.tg is not None:
                        to_delete = self.index.filter_unreferenced_msg_ids(msg_ids)
                        if to_delete:
                            self.tg.enqueue_delete(to_delete)
                        if not is_ignored_system_path(normalize_path(target_path)):
                            self.tg.mark_manifest_dirty()
                except (EntryNotFoundError, DirectoryNotEmptyError):
                    pass
            return

        if handle.dirty and not handle.is_dir:
            entry = self.index.get_by_id(handle.entry_id)
            if entry is None:
                return
            local = self._cache_path(entry.id)
            size = local.stat().st_size if local.exists() else entry.size
            if is_ignored_system_path(entry.path) or size == 0:
                self.index.update_entry(
                    entry.id,
                    size=size,
                    dirty=False,
                    sync_state="local_only",
                )
            else:
                self.index.update_entry(
                    entry.id,
                    size=size,
                    dirty=True,
                    sync_state="pending",
                )
                if self.tg is not None:
                    self.tg.enqueue_upload(entry.id)
            handle.dirty = False

    def Close(self, file_node, file_desc):
        handle: _OpenHandle = file_desc
        with handle.lock:
            handle.close_fp()
        self._release(handle.entry_id)
        if self.tg is not None:
            self.tg.evict_entry_sync(handle.entry_id)

    def GetDirInfoByName(self, file_node, file_desc, file_name, normalized_name, file_info):
        handle: _OpenHandle = file_desc
        parent = self.index.get_by_id(handle.entry_id)
        if parent is None:
            return (FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND, None, FileInfo())
        target = (
            f"/{file_name}"
            if parent.path == "/"
            else f"{parent.path}/{file_name}"
        )
        child = self.index.get_by_path(target)
        if child is None:
            return (FileSystemBase.STATUS_OBJECT_NAME_NOT_FOUND, None, FileInfo())
        return (
            FileSystemBase.STATUS_SUCCESS,
            child.name,
            _entry_to_file_info(child),
        )

    def ReadDirectoryEntry(
        self,
        file_node,
        file_desc,
        pattern,
        marker,
        context,
        file_name,
        file_info,
    ):
        handle: _OpenHandle = file_desc
        if context is None:
            parent = self.index.get_by_id(handle.entry_id)
            if parent is None or not parent.is_dir:
                return (False, None, None, FileInfo())
            parent_entry = (
                self.index.get_by_id(parent.parent_id)
                if parent.parent_id is not None
                else parent
            ) or parent
            children = self.index.list_dir(parent.path)
            snapshot: list[tuple[str, FileInfo]] = [
                (".", _entry_to_file_info(parent)),
                ("..", _entry_to_file_info(parent_entry)),
            ]
            for child in children:
                snapshot.append((child.name, _entry_to_file_info(child)))
            handle.dir_snapshot = snapshot

            idx = 0
            if marker is not None:
                marker_str = str(marker)
                for i, (ename, _) in enumerate(snapshot):
                    if ename == marker_str:
                        idx = i + 1
                        break
                else:
                    idx = len(snapshot)
        else:
            snapshot = handle.dir_snapshot or []
            idx = int(context)

        if idx >= len(snapshot):
            return (False, None, None, FileInfo())
        ename, einfo = snapshot[idx]
        return (True, idx + 1, ename, einfo)

def mount_drive(
    index: DriveIndex,
    tg: TelegramDriveService | None,
    *,
    drive_letter: str,
    cache_dir: Path,
    volume_label: str = "TG Drive",
    log=None,
) -> tuple[FileSystemHost, TgWinFspFileSystem]:
    fs = TgWinFspFileSystem(
        index,
        tg,
        cache_dir=cache_dir,
        volume_label=volume_label,
        log=log,
    )
    host = FileSystemHost(fs)
    mount_point = drive_letter.strip().rstrip("\\/")
    if len(mount_point) == 1:
        mount_point = f"{mount_point.upper()}:"
    status = host.Mount(mount_point, None, False, 0)
    if status != 0:
        host.Dispose()
        raise RuntimeError(
            f"WinFsp failed to mount at {mount_point} (NTSTATUS={status:#x}). "
            "Check that the drive letter is free."
        )
    return host, fs
