from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from tgdrive.config import IGNORED_SYSTEM_NAMES

_FILETIME_EPOCH_DIFF = 116444736000000000

def now_filetime() -> int:
    return int(time.time() * 10_000_000) + _FILETIME_EPOCH_DIFF

def unix_to_filetime(ts: float) -> int:
    if ts <= 0:
        return now_filetime()
    return int(ts * 10_000_000) + _FILETIME_EPOCH_DIFF

def normalize_path(raw_path: str) -> str:
    cleaned = raw_path.replace("\\", "/").strip()
    parts = [p for p in cleaned.split("/") if p and p != "."]
    if not parts:
        return "/"
    return "/" + "/".join(parts)

def split_parent_name(norm_path: str) -> tuple[str, str]:
    if norm_path == "/":
        return "/", ""
    idx = norm_path.rfind("/")
    if idx <= 0:
        return "/", norm_path[1:]
    return norm_path[:idx], norm_path[idx + 1 :]

def is_ignored_system_path(norm_path: str) -> bool:
    if norm_path == "/":
        return False
    parts = [p.lower() for p in norm_path.strip("/").split("/") if p]
    return any(part in IGNORED_SYSTEM_NAMES for part in parts)

class IndexErrorBase(Exception):
    pass

class EntryNotFoundError(IndexErrorBase):
    pass

class EntryAlreadyExistsError(IndexErrorBase):
    pass

class DirectoryNotEmptyError(IndexErrorBase):
    pass

class NotADirectoryError_(IndexErrorBase):
    pass

@dataclass
class FileEntry:
    id: int
    parent_id: int | None
    name: str
    path: str
    is_dir: bool
    size: int
    attributes: int
    ctime: int
    mtime: int
    atime: int
    msg_ids: list[int]
    dirty: bool
    sync_state: str
    sha256: str | None = None
    last_error: str | None = None
    archive_format: str = "raw"
    archive_member: str | None = None

    @property
    def win_path(self) -> str:
        return "\\" if self.path == "/" else self.path.replace("/", "\\")

    @property
    def uid(self) -> str:
        return f"TG-{self.id:06d}"

    @property
    def short_hash(self) -> str:
        return self.sha256[:12] if self.sha256 else ""

    @property
    def allocation_size(self) -> int:
        if self.is_dir or self.size == 0:
            return 0
        return ((self.size + 4095) // 4096) * 4096

class DriveIndex:

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    parent_id INTEGER REFERENCES entries(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    path TEXT NOT NULL,
                    lower_path TEXT NOT NULL UNIQUE,
                    is_dir INTEGER NOT NULL,
                    size INTEGER NOT NULL DEFAULT 0,
                    attributes INTEGER NOT NULL DEFAULT 32,
                    ctime INTEGER NOT NULL,
                    mtime INTEGER NOT NULL,
                    atime INTEGER NOT NULL,
                    msg_ids TEXT NOT NULL DEFAULT '[]',
                    dirty INTEGER NOT NULL DEFAULT 0,
                    sync_state TEXT NOT NULL DEFAULT 'synced',
                    sha256 TEXT,
                    last_error TEXT,
                    archive_format TEXT NOT NULL DEFAULT 'raw',
                    archive_member TEXT
                );
                """
            )
            existing_cols = {
                r["name"]
                for r in self._conn.execute("PRAGMA table_info(entries)").fetchall()
            }
            if "archive_format" not in existing_cols:
                self._conn.execute(
                    "ALTER TABLE entries ADD COLUMN archive_format TEXT NOT NULL DEFAULT 'raw';"
                )
            if "archive_member" not in existing_cols:
                self._conn.execute(
                    "ALTER TABLE entries ADD COLUMN archive_member TEXT;"
                )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_entries_parent ON entries(parent_id);"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_entries_sync ON entries(sync_state, dirty);"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_entries_sha256 ON entries(sha256);"
            )
            root = self._conn.execute(
                "SELECT id FROM entries WHERE lower_path = '/'",
            ).fetchone()
            if root is None:
                ft = now_filetime()
                self._conn.execute(
                    """
                    INSERT INTO entries (
                        parent_id, name, path, lower_path, is_dir, size,
                        attributes, ctime, mtime, atime, msg_ids, dirty, sync_state
                    ) VALUES (NULL, '', '/', '/', 1, 0, 16, ?, ?, ?, '[]', 0, 'synced')
                    """,
                    (ft, ft, ft),
                )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> FileEntry:
        return FileEntry(
            id=int(row["id"]),
            parent_id=int(row["parent_id"]) if row["parent_id"] is not None else None,
            name=str(row["name"]),
            path=str(row["path"]),
            is_dir=bool(row["is_dir"]),
            size=int(row["size"]),
            attributes=int(row["attributes"]),
            ctime=int(row["ctime"]),
            mtime=int(row["mtime"]),
            atime=int(row["atime"]),
            msg_ids=[int(x) for x in json.loads(row["msg_ids"] or "[]")],
            dirty=bool(row["dirty"]),
            sync_state=str(row["sync_state"]),
            sha256=row["sha256"],
            last_error=row["last_error"],
            archive_format=str(row["archive_format"] or "raw"),
            archive_member=row["archive_member"],
        )

    def get_by_id(self, entry_id: int) -> FileEntry | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM entries WHERE id = ?",
                (entry_id,),
            ).fetchone()
            return self._row_to_entry(row) if row else None

    def get_by_path(self, raw_path: str) -> FileEntry | None:
        norm = normalize_path(raw_path)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM entries WHERE lower_path = ?",
                (norm.lower(),),
            ).fetchone()
            return self._row_to_entry(row) if row else None

    def list_dir(self, raw_path: str) -> list[FileEntry]:
        parent = self.get_by_path(raw_path)
        if parent is None:
            raise EntryNotFoundError(raw_path)
        if not parent.is_dir:
            raise NotADirectoryError_(raw_path)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM entries
                WHERE parent_id = ?
                ORDER BY is_dir DESC, LOWER(name) ASC, name ASC
                """,
                (parent.id,),
            ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def list_recent(self, *, limit: int = 50) -> list[FileEntry]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM entries
                WHERE id != 1 AND is_dir = 0
                ORDER BY mtime DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def count_descendant_files(self, raw_path: str) -> int:
        norm = normalize_path(raw_path).lower()
        prefix = "/" if norm == "/" else f"{norm}/"
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM entries WHERE id != 1 AND is_dir = 0 AND lower_path LIKE ?",
                (f"{prefix}%",),
            ).fetchone()
            return int(row[0]) if row else 0

    def get_by_uid(self, uid_or_id: str) -> FileEntry | None:
        raw = uid_or_id.strip().upper()
        if raw.startswith("TG-"):
            raw = raw[3:]
        if not raw.isdigit():
            return None
        entry = self.get_by_id(int(raw))
        return None if (entry is None or entry.id == 1) else entry

    def get_by_hash(self, hash_prefix: str) -> list[FileEntry]:
        clean = hash_prefix.strip().lower()
        if not clean:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM entries WHERE id != 1 AND sha256 LIKE ? ORDER BY path ASC",
                (f"{clean}%",),
            ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def search(self, query: str, *, limit: int = 200) -> list[FileEntry]:
        q = query.strip()
        if not q:
            return []
        lower_q = q.lower()
        term = f"%{lower_q}%"

        uid_num: int | None = None
        if lower_q.startswith("tg-") and lower_q[3:].isdigit():
            uid_num = int(lower_q[3:])
        elif lower_q.startswith("#") and lower_q[1:].isdigit():
            uid_num = int(lower_q[1:])
        elif lower_q.isdigit():
            uid_num = int(lower_q)

        msg_num = lower_q[1:] if lower_q.startswith("#") and lower_q[1:].isdigit() else (
            lower_q if lower_q.isdigit() else None
        )

        clauses = ["lower_path LIKE ?"]
        params: list[object] = [term]

        if len(lower_q) >= 4 and all(c in "0123456789abcdef" for c in lower_q):
            clauses.append("sha256 LIKE ?")
            params.append(f"{lower_q}%")
        if uid_num is not None:
            clauses.append("id = ?")
            params.append(uid_num)
        if msg_num is not None:
            clauses.append("(msg_ids LIKE ? OR msg_ids LIKE ? OR msg_ids LIKE ? OR msg_ids = ?)")
            params.extend([f"[{msg_num},%", f"%, {msg_num},%", f"%, {msg_num}]", f"[{msg_num}]"])

        sql = f"""
            SELECT * FROM entries
            WHERE id != 1 AND ({' OR '.join(clauses)})
            ORDER BY is_dir DESC, LOWER(path) ASC
            LIMIT ?
        """
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def ensure_dirs(self, raw_path: str) -> FileEntry:
        norm = normalize_path(raw_path)
        if norm == "/":
            root = self.get_by_path("/")
            assert root is not None
            return root
        parts = [p for p in norm.strip("/").split("/") if p]
        cur = ""
        last: FileEntry | None = None
        for part in parts:
            cur = f"{cur}/{part}"
            existing = self.get_by_path(cur)
            if existing is not None:
                if not existing.is_dir:
                    raise NotADirectoryError_(cur)
                last = existing
            else:
                last = self.create_entry(cur, is_dir=True)
        assert last is not None
        return last

    def create_entry(
        self,
        raw_path: str,
        *,
        is_dir: bool,
        size: int = 0,
        attributes: int | None = None,
        msg_ids: list[int] | None = None,
        dirty: bool | None = None,
        sync_state: str | None = None,
    ) -> FileEntry:
        norm = normalize_path(raw_path)
        if norm == "/":
            raise EntryAlreadyExistsError("/")
        parent_path, name = split_parent_name(norm)
        with self._lock:
            existing = self.get_by_path(norm)
            if existing is not None:
                raise EntryAlreadyExistsError(norm)
            parent = self.get_by_path(parent_path)
            if parent is None:
                raise EntryNotFoundError(parent_path)
            if not parent.is_dir:
                raise NotADirectoryError_(parent_path)

            canonical_path = f"/{name}" if parent.path == "/" else f"{parent.path}/{name}"
            ft = now_filetime()
            attrs = attributes if attributes is not None else (0x10 if is_dir else 0x20)
            is_dirty = dirty if dirty is not None else (not is_dir)
            state = sync_state or ("synced" if is_dir else "local_only")
            cur = self._conn.execute(
                """
                INSERT INTO entries (
                    parent_id, name, path, lower_path, is_dir, size,
                    attributes, ctime, mtime, atime, msg_ids, dirty, sync_state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    parent.id,
                    name,
                    canonical_path,
                    canonical_path.lower(),
                    1 if is_dir else 0,
                    size,
                    attrs,
                    ft,
                    ft,
                    ft,
                    json.dumps(msg_ids or []),
                    1 if is_dirty else 0,
                    state,
                ),
            )
            created = self.get_by_id(int(cur.lastrowid))
            assert created is not None
            return created

    def update_entry(
        self,
        entry_id: int,
        *,
        size: int | None = None,
        attributes: int | None = None,
        ctime: int | None = None,
        mtime: int | None = None,
        atime: int | None = None,
        msg_ids: list[int] | None = None,
        dirty: bool | None = None,
        sync_state: str | None = None,
        sha256: str | None = None,
        last_error: str | None = None,
        clear_error: bool = False,
        archive_format: str | None = None,
        archive_member: str | None = None,
        clear_archive_member: bool = False,
    ) -> FileEntry:
        with self._lock:
            entry = self.get_by_id(entry_id)
            if entry is None:
                raise EntryNotFoundError(str(entry_id))
            fields: list[str] = []
            params: list[object] = []
            if size is not None:
                fields.append("size = ?")
                params.append(int(size))
            if attributes is not None:
                fields.append("attributes = ?")
                params.append(int(attributes))
            if ctime is not None and ctime > 0:
                fields.append("ctime = ?")
                params.append(int(ctime))
            if mtime is not None and mtime > 0:
                fields.append("mtime = ?")
                params.append(int(mtime))
            if atime is not None and atime > 0:
                fields.append("atime = ?")
                params.append(int(atime))
            if msg_ids is not None:
                fields.append("msg_ids = ?")
                params.append(json.dumps([int(m) for m in msg_ids]))
            if dirty is not None:
                fields.append("dirty = ?")
                params.append(1 if dirty else 0)
            if sync_state is not None:
                fields.append("sync_state = ?")
                params.append(sync_state)
            if sha256 is not None:
                fields.append("sha256 = ?")
                params.append(sha256)
            if clear_error:
                fields.append("last_error = NULL")
            elif last_error is not None:
                fields.append("last_error = ?")
                params.append(last_error)
            if archive_format is not None:
                fields.append("archive_format = ?")
                params.append(archive_format)
            if clear_archive_member:
                fields.append("archive_member = NULL")
            elif archive_member is not None:
                fields.append("archive_member = ?")
                params.append(archive_member)

            if fields:
                params.append(entry_id)
                self._conn.execute(
                    f"UPDATE entries SET {', '.join(fields)} WHERE id = ?",
                    params,
                )
            updated = self.get_by_id(entry_id)
            assert updated is not None
            return updated

    def delete_entry(self, raw_path: str) -> list[int]:
        norm = normalize_path(raw_path)
        if norm == "/":
            raise PermissionError("Cannot delete root directory")
        with self._lock:
            entry = self.get_by_path(norm)
            if entry is None:
                raise EntryNotFoundError(norm)
            if entry.is_dir:
                child = self._conn.execute(
                    "SELECT id FROM entries WHERE parent_id = ? LIMIT 1",
                    (entry.id,),
                ).fetchone()
                if child is not None:
                    raise DirectoryNotEmptyError(norm)
            msg_ids = list(entry.msg_ids)
            self._conn.execute("DELETE FROM entries WHERE id = ?", (entry.id,))
            return msg_ids

    def rename_entry(
        self,
        old_raw_path: str,
        new_raw_path: str,
        *,
        replace: bool = False,
    ) -> tuple[FileEntry, list[int]]:
        old_norm = normalize_path(old_raw_path)
        new_norm = normalize_path(new_raw_path)
        if old_norm == "/" or new_norm == "/":
            raise PermissionError("Cannot rename root directory")

        with self._lock:
            src = self.get_by_path(old_norm)
            if src is None:
                raise EntryNotFoundError(old_norm)

            new_parent_path, new_name = split_parent_name(new_norm)
            new_parent = self.get_by_path(new_parent_path)
            if new_parent is None:
                raise EntryNotFoundError(new_parent_path)
            if not new_parent.is_dir:
                raise NotADirectoryError_(new_parent_path)

            if src.is_dir and (
                new_norm.lower() == src.path.lower()
                or new_norm.lower().startswith(src.path.lower() + "/")
            ):
                if new_norm.lower() != src.path.lower():
                    raise ValueError("Cannot move a directory into itself")

            canonical_new_path = (
                f"/{new_name}"
                if new_parent.path == "/"
                else f"{new_parent.path}/{new_name}"
            )
            replaced_msg_ids: list[int] = []

            self._conn.execute("BEGIN IMMEDIATE")
            try:
                dst = self.get_by_path(canonical_new_path)
                if dst is not None and dst.id != src.id:
                    if not replace:
                        raise EntryAlreadyExistsError(canonical_new_path)
                    if dst.is_dir:
                        raise EntryAlreadyExistsError(canonical_new_path)
                    replaced_msg_ids = list(dst.msg_ids)
                    self._conn.execute("DELETE FROM entries WHERE id = ?", (dst.id,))

                ft = now_filetime()
                old_prefix = src.path
                old_lower_prefix = src.path.lower()

                self._conn.execute(
                    """
                    UPDATE entries
                    SET parent_id = ?, name = ?, path = ?, lower_path = ?, mtime = ?
                    WHERE id = ?
                    """,
                    (
                        new_parent.id,
                        new_name,
                        canonical_new_path,
                        canonical_new_path.lower(),
                        ft,
                        src.id,
                    ),
                )

                if src.is_dir and old_prefix.lower() != canonical_new_path.lower():
                    descendants = self._conn.execute(
                        "SELECT id, path FROM entries WHERE lower_path LIKE ?",
                        (old_lower_prefix + "/%",),
                    ).fetchall()
                    for row in descendants:
                        suffix = str(row["path"])[len(old_prefix) :]
                        updated_path = canonical_new_path + suffix
                        self._conn.execute(
                            "UPDATE entries SET path = ?, lower_path = ? WHERE id = ?",
                            (updated_path, updated_path.lower(), int(row["id"])),
                        )

                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

            updated = self.get_by_id(src.id)
            assert updated is not None
            return updated, replaced_msg_ids

    def list_pending_uploads(self) -> list[FileEntry]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM entries
                WHERE is_dir = 0 AND size > 0 AND (dirty = 1 OR sync_state = 'pending')
                ORDER BY mtime ASC
                """
            ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def get_stats(self) -> dict[str, int]:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE is_dir = 0) AS file_count,
                    COUNT(*) FILTER (WHERE is_dir = 1 AND id != 1) AS dir_count,
                    COALESCE(SUM(size) FILTER (WHERE is_dir = 0), 0) AS total_bytes,
                    COUNT(*) FILTER (WHERE is_dir = 0 AND (dirty = 1 OR sync_state IN ('pending', 'uploading'))) AS pending_count,
                    COUNT(*) FILTER (WHERE is_dir = 0 AND sync_state = 'error') AS error_count
                FROM entries
                """
            ).fetchone()
            return {
                "files": int(row["file_count"]),
                "dirs": int(row["dir_count"]),
                "total_bytes": int(row["total_bytes"]),
                "pending": int(row["pending_count"]),
                "errors": int(row["error_count"]),
            }

    def filter_unreferenced_msg_ids(self, msg_ids: list[int]) -> list[int]:
        if not msg_ids:
            return []
        unique = [int(m) for m in dict.fromkeys(msg_ids)]
        with self._lock:
            unreferenced: list[int] = []
            for mid in unique:
                row = self._conn.execute(
                    """
                    SELECT id FROM entries
                    WHERE msg_ids LIKE ? OR msg_ids LIKE ? OR msg_ids LIKE ? OR msg_ids = ?
                    LIMIT 1
                    """,
                    (f"[{mid},%", f"%, {mid},%", f"%, {mid}]", f"[{mid}]"),
                ).fetchone()
                if row is None:
                    unreferenced.append(mid)
            return unreferenced

    def find_by_msg_ids(self, msg_ids: list[int]) -> list[FileEntry]:
        if not msg_ids:
            return []
        target = json.dumps([int(m) for m in msg_ids])
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM entries WHERE is_dir = 0 AND msg_ids = ?",
                (target,),
            ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def export_manifest(self) -> dict:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT path, is_dir, size, attributes, ctime, mtime, msg_ids, sha256,
                       archive_format, archive_member
                FROM entries
                WHERE id != 1
                ORDER BY is_dir DESC, path ASC
                """
            ).fetchall()
            items = []
            for r in rows:
                msg_ids = json.loads(r["msg_ids"] or "[]")
                if not r["is_dir"] and not msg_ids and int(r["size"]) > 0:
                    continue
                items.append(
                    {
                        "path": str(r["path"]),
                        "is_dir": bool(r["is_dir"]),
                        "size": int(r["size"]),
                        "attributes": int(r["attributes"]),
                        "ctime": int(r["ctime"]),
                        "mtime": int(r["mtime"]),
                        "msg_ids": [int(x) for x in msg_ids],
                        "sha256": r["sha256"],
                        "archive_format": str(r["archive_format"] or "raw"),
                        "archive_member": r["archive_member"],
                    }
                )
            return {"version": 2, "exported_at": int(time.time()), "entries": items}

    def import_manifest(self, manifest: dict) -> int:
        entries = manifest.get("entries") or []
        imported = 0
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                for item in entries:
                    norm = normalize_path(str(item["path"]))
                    if norm == "/" or is_ignored_system_path(norm):
                        continue
                    is_dir = bool(item.get("is_dir", False))
                    parent_path, name = split_parent_name(norm)
                    parent = self.ensure_dirs(parent_path)
                    existing = self.get_by_path(norm)
                    msg_ids = [int(x) for x in (item.get("msg_ids") or [])]
                    size = int(item.get("size", 0))
                    attrs = int(item.get("attributes", 0x10 if is_dir else 0x20))
                    ctime = int(item.get("ctime") or now_filetime())
                    mtime = int(item.get("mtime") or now_filetime())
                    sha256 = item.get("sha256")
                    archive_format = str(item.get("archive_format") or "raw")
                    archive_member = item.get("archive_member")
                    if existing is None:
                        canonical = f"/{name}" if parent.path == "/" else f"{parent.path}/{name}"
                        self._conn.execute(
                            """
                            INSERT INTO entries (
                                parent_id, name, path, lower_path, is_dir, size,
                                attributes, ctime, mtime, atime, msg_ids, dirty,
                                sync_state, sha256, archive_format, archive_member
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'synced', ?, ?, ?)
                            """,
                            (
                                parent.id,
                                name,
                                canonical,
                                canonical.lower(),
                                1 if is_dir else 0,
                                size,
                                attrs,
                                ctime,
                                mtime,
                                mtime,
                                json.dumps(msg_ids),
                                sha256,
                                archive_format,
                                archive_member,
                            ),
                        )
                        imported += 1
                    elif not existing.dirty and not is_dir and msg_ids:
                        if existing.msg_ids != msg_ids or existing.size != size or existing.archive_format != archive_format:
                            self._conn.execute(
                                """
                                UPDATE entries
                                SET size = ?, attributes = ?, mtime = ?, msg_ids = ?,
                                    sync_state = 'synced', sha256 = ?,
                                    archive_format = ?, archive_member = ?, last_error = NULL
                                WHERE id = ?
                                """,
                                (
                                    size,
                                    attrs,
                                    mtime,
                                    json.dumps(msg_ids),
                                    sha256,
                                    archive_format,
                                    archive_member,
                                    existing.id,
                                ),
                            )
                            imported += 1
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return imported
