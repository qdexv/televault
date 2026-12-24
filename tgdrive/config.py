from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

APP_NAME = "TeleVault"
BASE_DIR = Path(__file__).resolve().parent.parent

def _default_data_dir() -> Path:
    env = os.environ.get("TGDRIVE_DATA_DIR")
    if env:
        return Path(env)
    if getattr(sys, "frozen", False):
        local_app = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return local_app / APP_NAME
    return BASE_DIR / "data"

DEFAULT_DATA_DIR = _default_data_dir()
WINFSP_MSIL_DLL = Path(
    os.environ.get(
        "TGDRIVE_WINFSP_DLL",
        r"C:\Program Files (x86)\WinFsp\bin\winfsp-msil.dll",
    )
)

CHUNK_SIZE_BYTES = 1900 * 1024 * 1024
MANIFEST_MARKER = "[TGDRIVE_MANIFEST]"
FILE_CAPTION_PREFIX = "[TGDRIVE]"

IGNORED_SYSTEM_NAMES = frozenset(
    {
        "desktop.ini",
        "thumbs.db",
        "$recycle.bin",
        "system volume information",
        "autorun.inf",
    }
)

@dataclass
class AppConfig:
    api_id: int | None = None
    api_hash: str | None = None
    channel_id: int | None = None
    channel_access_hash: int | None = None
    channel_title: str = "TeleVault"
    drive_letter: str = "T:"
    cache_max_mb: int = 0
    auto_evict: bool = True
    cache_dir: str | None = None
    manifest_msg_id: int | None = None
    upload_workers: int = 8
    chunk_concurrency: int = 12
    zip_files: bool = True
    tutorial_seen: bool = False

    def normalized_drive(self) -> str:
        letter = (self.drive_letter or "T:").strip().rstrip("\\/")
        if len(letter) == 1 and letter.isalpha():
            letter = f"{letter.upper()}:"
        elif len(letter) == 2 and letter[0].isalpha() and letter[1] == ":":
            letter = f"{letter[0].upper()}:"
        return letter

class ConfigStore:

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir or DEFAULT_DATA_DIR)
        self.default_cache_dir = self.data_dir / "cache"
        self.config_path = self.data_dir / "config.json"
        self.session_path = self.data_dir / "tgdrive"
        self.index_path = self.data_dir / "index.db"
        self._cache_dir = self.default_cache_dir
        self.ensure_dirs()
        cfg = self.load()
        if cfg.cache_dir:
            self.set_cache_dir(cfg.cache_dir)

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir

    def set_cache_dir(self, path: str | Path | None) -> Path:
        target = Path(path).expanduser() if path else self.default_cache_dir
        target.mkdir(parents=True, exist_ok=True)
        self._cache_dir = target
        return self._cache_dir

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.default_cache_dir.mkdir(parents=True, exist_ok=True)

    def load(self) -> AppConfig:
        raw: dict = {}
        if self.config_path.exists():
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))

        env_api_id = os.environ.get("TGDRIVE_API_ID")
        env_api_hash = os.environ.get("TGDRIVE_API_HASH")
        env_drive = os.environ.get("TGDRIVE_DRIVE")
        env_title = os.environ.get("TGDRIVE_CHANNEL_TITLE")

        cfg = AppConfig(
            api_id=int(env_api_id) if env_api_id else raw.get("api_id"),
            api_hash=env_api_hash or raw.get("api_hash"),
            channel_id=raw.get("channel_id"),
            channel_access_hash=raw.get("channel_access_hash"),
            channel_title=env_title or raw.get("channel_title") or "TeleVault",
            drive_letter=env_drive or raw.get("drive_letter") or "T:",
            cache_max_mb=max(0, int(raw.get("cache_max_mb", 0))),
            auto_evict=bool(raw.get("auto_evict", True)),
            cache_dir=raw.get("cache_dir") or None,
            manifest_msg_id=raw.get("manifest_msg_id"),
            upload_workers=max(1, min(12, int(raw.get("upload_workers", 8)))),
            chunk_concurrency=max(1, min(16, int(raw.get("chunk_concurrency", 12)))),
            zip_files=bool(raw.get("zip_files", True)),
            tutorial_seen=bool(raw.get("tutorial_seen", False)),
        )
        return cfg

    def save(self, cfg: AppConfig) -> None:
        self.ensure_dirs()
        tmp_path = self.config_path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(asdict(cfg), indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(self.config_path)
