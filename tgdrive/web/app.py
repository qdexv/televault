from __future__ import annotations

import json
import mimetypes
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask

from tgdrive.controller import DriveController
from tgdrive.index import (
    EntryAlreadyExistsError,
    EntryNotFoundError,
    FileEntry,
    NotADirectoryError_,
    is_ignored_system_path,
    normalize_path,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
_FILETIME_EPOCH_DIFF = 116444736000000000

def _filetime_to_unix(ft: int) -> float:
    if ft <= _FILETIME_EPOCH_DIFF:
        return 0.0
    return (ft - _FILETIME_EPOCH_DIFF) / 10_000_000.0

def _serialize_entry(entry: FileEntry, cache_dir: Path) -> dict:
    cached = (cache_dir / f"{entry.id}.bin").exists() if not entry.is_dir else False
    return {
        "id": entry.id,
        "uid": entry.uid,
        "name": entry.name,
        "path": entry.path,
        "is_dir": entry.is_dir,
        "size": entry.size,
        "mtime": _filetime_to_unix(entry.mtime),
        "msg_ids": entry.msg_ids,
        "dirty": entry.dirty,
        "sync_state": entry.sync_state,
        "sha256": entry.sha256,
        "short_hash": entry.short_hash,
        "archive_format": entry.archive_format,
        "archive_member": entry.archive_member,
        "last_error": entry.last_error,
        "cached": cached,
    }

class MkdirRequest(BaseModel):
    parent: str = "/"
    name: str

class RenameRequest(BaseModel):
    old_path: str
    new_path: str
    replace: bool = False

class DeleteRequest(BaseModel):
    path: str
    recursive: bool = True

class RetryRequest(BaseModel):
    entry_id: int

class MountRequest(BaseModel):
    drive_letter: str | None = None

class SettingsRequest(BaseModel):
    drive_letter: str | None = None
    channel_title: str | None = None
    cache_max_mb: int | None = None
    auto_evict: bool | None = None
    cache_dir: str | None = None
    upload_workers: int | None = None
    chunk_concurrency: int | None = None
    zip_files: bool | None = None

class PackFolderRequest(BaseModel):
    path: str

def create_app(controller: DriveController) -> FastAPI:
    app = FastAPI(title="TG Drive", version="0.1.0")
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def home() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(content=html)

    @app.get("/api/status")
    def get_status() -> dict:
        return controller.status_snapshot()

    @app.get("/api/logs")
    def get_logs(since: int = Query(0, ge=0)) -> dict:
        return {"logs": controller.get_logs(since_id=since)}

    @app.get("/api/files")
    def list_files(
        path: str = Query("/"),
        q: str = Query(""),
    ) -> dict:
        norm = normalize_path(path)
        if q.strip():
            items = controller.index.search(q.strip())
            return {
                "path": norm,
                "query": q.strip(),
                "entries": [_serialize_entry(e, controller.store.cache_dir) for e in items],
            }
        try:
            items = controller.index.list_dir(norm)
        except EntryNotFoundError:
            raise HTTPException(status_code=404, detail=f"Folder not found: {norm}")
        except NotADirectoryError_:
            raise HTTPException(status_code=400, detail=f"Not a directory: {norm}")
        return {
            "path": norm,
            "query": "",
            "entries": [_serialize_entry(e, controller.store.cache_dir) for e in items],
        }

    @app.post("/api/mkdir")
    def make_dir(body: MkdirRequest) -> dict:
        name = body.name.strip().strip("\\/")
        if not name or "/" in name or "\\" in name or name in (".", ".."):
            raise HTTPException(status_code=400, detail="Invalid folder name")
        parent_norm = normalize_path(body.parent)
        target = f"/{name}" if parent_norm == "/" else f"{parent_norm}/{name}"
        try:
            entry = controller.index.create_entry(target, is_dir=True)
        except EntryAlreadyExistsError:
            raise HTTPException(status_code=409, detail="Folder already exists")
        except EntryNotFoundError:
            raise HTTPException(status_code=404, detail="Parent folder not found")
        except NotADirectoryError_:
            raise HTTPException(status_code=400, detail="Parent is not a directory")
        if controller.tg is not None and not is_ignored_system_path(entry.path):
            controller.tg.mark_manifest_dirty()
        controller.log(f"Created folder {entry.path}")
        return {"entry": _serialize_entry(entry, controller.store.cache_dir)}

    @app.post("/api/upload")
    def upload_files(
        path: str = Form("/"),
        files: list[UploadFile] = File(...),
    ) -> dict:
        created: list[dict] = []
        for upload in files:
            try:
                entry = controller.save_uploaded_file(
                    path,
                    upload.filename or "untitled",
                    upload.file,
                )
                created.append(_serialize_entry(entry, controller.store.cache_dir))
                controller.log(f"Queued upload {entry.path} ({entry.size:,} bytes)")
            except IsADirectoryError:
                raise HTTPException(
                    status_code=409,
                    detail=f"A folder with that name already exists: {upload.filename}",
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            finally:
                upload.file.close()
        return {"uploaded": created}

    @app.post("/api/upload-folder")
    def upload_folder(
        path: str = Form("/"),
        folder_name: str = Form(...),
        relative_paths: str = Form(...),
        files: list[UploadFile] = File(...),
    ) -> dict:
        clean_folder = folder_name.strip().strip("\\/")
        if not clean_folder or "/" in clean_folder or "\\" in clean_folder or clean_folder in (".", ".."):
            raise HTTPException(status_code=400, detail="Invalid folder name")
        try:
            rel_list = json.loads(relative_paths)
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid relative_paths JSON")
        if len(rel_list) != len(files):
            raise HTTPException(status_code=400, detail="Mismatch between files and relative_paths")

        base = normalize_path(path)
        target_folder = f"/{clean_folder}" if base == "/" else f"{base}/{clean_folder}"
        pairs = [(str(rel_list[i]), files[i].file) for i in range(len(files))]
        try:
            entries = controller.save_folder_bundle(target_folder, pairs)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        finally:
            for f in files:
                f.file.close()
        return {
            "folder": target_folder,
            "uploaded": [_serialize_entry(e, controller.store.cache_dir) for e in entries],
        }

    @app.post("/api/pack-folder")
    def pack_folder(body: PackFolderRequest) -> dict:
        try:
            entries = controller.pack_existing_folder(body.path)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"Folder not found: {body.path}")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        return {
            "packed": len(entries),
            "entries": [_serialize_entry(e, controller.store.cache_dir) for e in entries],
        }

    @app.get("/api/download")
    def download_file(
        path: str = Query(...),
        inline: int = Query(0),
    ) -> FileResponse:
        try:
            entry, local = controller.prepare_download(path)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"File not found: {path}")
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc))

        media_type, _ = mimetypes.guess_type(entry.name)
        disposition = "inline" if inline else "attachment"
        return FileResponse(
            path=str(local),
            media_type=media_type or "application/octet-stream",
            filename=entry.name,
            content_disposition_type=disposition,
            background=BackgroundTask(controller.evict_entry, entry.id),
        )

    @app.post("/api/rename")
    def rename_item(body: RenameRequest) -> dict:
        try:
            updated, replaced_ids = controller.index.rename_entry(
                body.old_path,
                body.new_path,
                replace=body.replace,
            )
        except EntryNotFoundError:
            raise HTTPException(status_code=404, detail="Source or target parent not found")
        except EntryAlreadyExistsError:
            raise HTTPException(status_code=409, detail="Destination already exists")
        except (NotADirectoryError_, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        if controller.tg is not None:
            if replaced_ids:
                controller.tg.enqueue_delete(replaced_ids)
            if not is_ignored_system_path(updated.path):
                controller.tg.mark_manifest_dirty()
        controller.log(f"Renamed {body.old_path} -> {updated.path}")
        return {"entry": _serialize_entry(updated, controller.store.cache_dir)}

    @app.post("/api/delete")
    def delete_item(body: DeleteRequest) -> dict:
        try:
            deleted = controller.delete_path(body.path, recursive=body.recursive)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"Not found: {body.path}")
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"deleted": deleted}

    @app.post("/api/retry")
    def retry_upload(body: RetryRequest) -> dict:
        try:
            entry = controller.retry_upload(body.entry_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return {"entry": _serialize_entry(entry, controller.store.cache_dir)}

    @app.post("/api/connect")
    def connect_telegram() -> dict:
        try:
            controller.start_telegram()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return controller.status_snapshot()

    @app.post("/api/mount")
    def mount_drive_api(body: MountRequest) -> dict:
        try:
            drive = controller.mount(body.drive_letter)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"mounted_drive": drive, "status": controller.status_snapshot()}

    @app.post("/api/unmount")
    def unmount_drive_api() -> dict:
        controller.unmount()
        return {"status": controller.status_snapshot()}

    @app.post("/api/sync")
    def sync_channel_api() -> dict:
        try:
            count = controller.sync_channel()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"synced": count, "status": controller.status_snapshot()}

    @app.post("/api/cache/clear")
    def clear_cache_api() -> dict:
        result = controller.clear_synced_cache()
        return {**result, "status": controller.status_snapshot()}

    @app.post("/api/settings")
    def save_settings_api(body: SettingsRequest) -> dict:
        controller.update_settings(
            drive_letter=body.drive_letter,
            channel_title=body.channel_title,
            cache_max_mb=body.cache_max_mb,
            auto_evict=body.auto_evict,
            cache_dir=body.cache_dir,
            upload_workers=body.upload_workers,
            chunk_concurrency=body.chunk_concurrency,
            zip_files=body.zip_files,
        )
        return controller.status_snapshot()

    return app
