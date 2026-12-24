from __future__ import annotations

import argparse
import asyncio
import shutil
import signal
import threading
import time
import webbrowser
from pathlib import Path

from rich.console import Console
from rich.table import Table

from tgdrive.config import ConfigStore
from tgdrive.controller import DriveController
from tgdrive.index import DriveIndex, normalize_path
from tgdrive.telegram_backend import (
    TelegramDriveService,
    ensure_authorized_client,
    ensure_private_channel,
    is_valid_api_id,
)

console = Console()

def _log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    console.print(f"[dim]{ts}[/dim] {msg}", highlight=False)

def _format_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"

async def _login_async(store: ConfigStore, drive: str | None, channel_title: str | None) -> None:
    cfg = store.load()
    if drive:
        cfg.drive_letter = drive
    if channel_title:
        cfg.channel_title = channel_title
    client, cfg = await ensure_authorized_client(store, cfg, interactive=True, log=_log)
    try:
        _, cfg = await ensure_private_channel(client, store, cfg, log=_log)
        me = await client.get_me()
        username = f"@{me.username}" if getattr(me, "username", None) else str(me.id)
        console.print(
            f"[green]Signed in as {me.first_name} ({username}).[/green] "
            f"Private channel: [bold]{cfg.channel_title}[/bold] (id={cfg.channel_id})"
        )
    finally:
        await client.disconnect()

def cmd_login(args: argparse.Namespace) -> int:
    store = ConfigStore()
    asyncio.run(_login_async(store, args.drive, args.channel))
    return 0

def _run_web_server(
    store: ConfigStore,
    *,
    host: str,
    port: int,
    do_mount: bool,
    drive: str | None,
    do_sync: bool,
    open_browser: bool,
) -> int:
    import uvicorn
    from tgdrive.web.app import create_app

    cfg = store.load()
    if drive:
        cfg.drive_letter = drive
        store.save(cfg)

    if (
        not is_valid_api_id(cfg.api_id)
        or not cfg.api_hash
        or not store.session_path.with_suffix(".session").exists()
    ):
        asyncio.run(_login_async(store, cfg.drive_letter, None))

    controller = DriveController(store)
    try:
        _log("Connecting to Telegram...")
        controller.start_telegram()
        if do_sync:
            _log("Syncing index from private channel...")
            controller.sync_channel()
        if do_mount:
            _log("Mounting Windows drive...")
            controller.mount(drive)

        app = create_app(controller)
        url = f"http://{host}:{port}"
        console.print(f"[bold green]TG Drive Web UI running at {url}[/bold green]")
        if controller._mounted_drive:
            console.print(f"Mounted Windows drive: [bold]{controller._mounted_drive}[/bold]\\")
        if open_browser:
            threading.Timer(0.6, lambda: webbrowser.open(url)).start()

        uvicorn.run(app, host=host, port=port, log_level="warning")
    finally:
        _log("Shutting down Web UI and flushing pending transfers...")
        controller.shutdown()
        _log("Stopped cleanly.")
    return 0

def cmd_web(args: argparse.Namespace) -> int:
    store = ConfigStore()
    return _run_web_server(
        store,
        host=args.host,
        port=args.port,
        do_mount=args.mount,
        drive=args.drive,
        do_sync=args.sync,
        open_browser=not args.no_browser,
    )

def cmd_desktop(args: argparse.Namespace) -> int:
    from tgdrive.desktop.app import run_desktop_app

    return run_desktop_app(
        auto_mount=not args.no_mount,
        start_hidden=args.hidden,
    )

def cmd_mount(args: argparse.Namespace) -> int:
    store = ConfigStore()
    if args.web:
        return _run_web_server(
            store,
            host=args.host,
            port=args.port,
            do_mount=True,
            drive=args.drive,
            do_sync=args.sync,
            open_browser=not args.no_browser,
        )
    cfg = store.load()
    if args.drive:
        cfg.drive_letter = args.drive
        store.save(cfg)

    if (
        not is_valid_api_id(cfg.api_id)
        or not cfg.api_hash
        or not store.session_path.with_suffix(".session").exists()
    ):
        asyncio.run(_login_async(store, cfg.drive_letter, args.channel))
        cfg = store.load()
    elif not cfg.channel_id or not cfg.channel_access_hash:
        async def _verify_channel() -> None:
            client, updated_cfg = await ensure_authorized_client(
                store, cfg, interactive=True, log=_log
            )
            try:
                await ensure_private_channel(client, store, updated_cfg, log=_log)
            finally:
                await client.disconnect()

        asyncio.run(_verify_channel())
        cfg = store.load()

    drive_letter = cfg.normalized_drive()
    index = DriveIndex(store.index_path)
    tg = TelegramDriveService(store, index, log=_log)
    host = None
    stop_event = threading.Event()

    def _on_signal(signum, frame) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    try:
        _log("Connecting to Telegram...")
        tg.start()
        if args.sync:
            imported = tg.sync_from_channel()
            _log(f"Synced {imported} entry(s) from channel.")

        from tgdrive.winfsp_drive import mount_drive

        host, _ = mount_drive(
            index,
            tg,
            drive_letter=drive_letter,
            cache_dir=store.cache_dir,
            volume_label=cfg.channel_title,
            log=_log,
        )
        console.print(
            f"[bold green]TG Drive mounted at {drive_letter}\\[/bold green] "
            f"(channel: {cfg.channel_title}, id={cfg.channel_id}). "
            "Press Ctrl+C to flush pending uploads and unmount."
        )
        while not stop_event.is_set():
            stop_event.wait(timeout=0.5)
    finally:
        _log("Unmounting drive and flushing pending transfers...")
        if host is not None:
            try:
                host.Unmount()
            finally:
                host.Dispose()
        tg.stop(flush_timeout=60.0)
        index.close()
        _log("Cleanly unmounted.")
    return 0

def cmd_ls(args: argparse.Namespace) -> int:
    store = ConfigStore()
    index = DriveIndex(store.index_path)
    try:
        target = normalize_path(args.path or "/")
        entries = index.list_dir(target)
        table = Table(title=f"TG Drive: {target}")
        table.add_column("Type", width=5)
        table.add_column("Name")
        table.add_column("Size", justify="right")
        table.add_column("Status")
        for item in entries:
            table.add_row(
                "DIR" if item.is_dir else "FILE",
                item.name,
                "-" if item.is_dir else _format_size(item.size),
                item.sync_state,
            )
        console.print(table)
    finally:
        index.close()
    return 0

def cmd_put(args: argparse.Namespace) -> int:
    src = Path(args.local_path).expanduser().resolve()
    if not src.exists():
        console.print(f"[red]Local path not found: {src}[/red]")
        return 1

    remote = normalize_path(args.remote_path or f"/{src.name}")
    if remote.endswith("/") and remote != "/":
        remote = f"{remote}{src.name}"

    store = ConfigStore()
    index = DriveIndex(store.index_path)
    tg = TelegramDriveService(store, index, log=_log)
    try:
        tg.start()
        if src.is_dir():
            items = [
                (p.relative_to(src).as_posix(), p)
                for p in sorted(src.rglob("*"))
                if p.is_file()
            ]
            if not items:
                index.ensure_dirs(remote)
                tg.mark_manifest_dirty()
                console.print(f"[green]Created empty folder {remote}[/green]")
                return 0
            entries = tg.upload_folder_bundle(remote, items)
            console.print(
                f"[green]Uploaded folder {src.name} -> {remote} as Telegram .zip bundle[/green] "
                f"({len(entries)} file(s))"
            )
            return 0

        parent_path = "/" if remote.count("/") == 1 else remote.rsplit("/", 1)[0]
        index.ensure_dirs(parent_path)
        existing = index.get_by_path(remote)
        if existing is None:
            entry = index.create_entry(remote, is_dir=False, size=src.stat().st_size, dirty=True, sync_state="pending")
        else:
            if existing.is_dir:
                entry = index.create_entry(f"{remote}/{src.name}", is_dir=False, size=src.stat().st_size, dirty=True, sync_state="pending")
            else:
                entry = existing
        shutil.copyfile(src, tg.cache_path(entry.id))
        updated = tg.upload_now(entry.id)
        tg.mark_manifest_dirty()
        console.print(
            f"[green]Uploaded {src.name} -> {updated.path}[/green] "
            f"(uid={updated.uid}, msg_ids={updated.msg_ids}, archive={updated.archive_format})"
        )
    finally:
        tg.stop(flush_timeout=30.0)
        index.close()
    return 0

def cmd_pack(args: argparse.Namespace) -> int:
    ctrl = DriveController()
    try:
        ctrl.start_telegram()
        entries = ctrl.pack_existing_folder(args.remote_folder)
        console.print(
            f"[green]Packed {args.remote_folder} into Telegram .zip bundle[/green] "
            f"({len(entries)} file(s))"
        )
    finally:
        ctrl.shutdown()
    return 0

def cmd_get(args: argparse.Namespace) -> int:
    remote = normalize_path(args.remote_path)
    store = ConfigStore()
    index = DriveIndex(store.index_path)
    tg = TelegramDriveService(store, index, log=_log)
    try:
        entry = index.get_by_path(remote)
        if entry is None or entry.is_dir:
            console.print(f"[red]Remote file not found: {remote}[/red]")
            return 1
        dst = Path(args.local_path or entry.name).expanduser().resolve()
        if dst.is_dir():
            dst = dst / entry.name
        tg.start()
        cached = tg.ensure_cached(entry.id)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cached, dst)
        console.print(f"[green]Downloaded {entry.path} -> {dst}[/green]")
    finally:
        tg.stop(flush_timeout=10.0)
        index.close()
    return 0

def cmd_sync(args: argparse.Namespace) -> int:
    store = ConfigStore()
    index = DriveIndex(store.index_path)
    tg = TelegramDriveService(store, index, log=_log)
    try:
        tg.start()
        count = tg.sync_from_channel()
        console.print(f"[green]Synced {count} entry(s) from private Telegram channel.[/green]")
    finally:
        tg.stop(flush_timeout=10.0)
        index.close()
    return 0

def cmd_status(args: argparse.Namespace) -> int:
    store = ConfigStore()
    cfg = store.load()
    index = DriveIndex(store.index_path)
    try:
        stats = index.get_stats()
        console.print(f"Drive letter : {cfg.normalized_drive()}\\")
        console.print(f"Channel      : {cfg.channel_title} (id={cfg.channel_id or 'not set'})")
        console.print(f"Session      : {store.session_path.with_suffix('.session')}")
        console.print(f"Files / Dirs : {stats['files']} / {stats['dirs']}")
        console.print(f"Total size   : {_format_size(stats['total_bytes'])}")
        console.print(f"Pending/Error: {stats['pending']} pending, {stats['errors']} error(s)")
    finally:
        index.close()
    return 0

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tgdrive",
        description="Mount a private Telegram channel as a Windows drive letter.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_login = sub.add_parser("login", help="Sign in with api_id/api_hash and auto-create private channel")
    p_login.add_argument("--drive", default=None, help="Preferred drive letter (default: T:)")
    p_login.add_argument("--channel", default=None, help="Private channel title (default: TG Drive)")
    p_login.set_defaults(func=cmd_login)

    p_mount = sub.add_parser("mount", help="Mount TG Drive as a Windows drive letter")
    p_mount.add_argument("--drive", default=None, help="Drive letter (e.g. T:)")
    p_mount.add_argument("--channel", default=None, help="Private channel title if first setup")
    p_mount.add_argument("--sync", action="store_true", help="Pull latest manifest from Telegram on startup")
    p_mount.add_argument("--web", action="store_true", help="Also start the Web UI dashboard")
    p_mount.add_argument("--host", default="127.0.0.1", help="Web UI bind host (default: 127.0.0.1)")
    p_mount.add_argument("--port", type=int, default=8765, help="Web UI port (default: 8765)")
    p_mount.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    p_mount.set_defaults(func=cmd_mount)

    p_web = sub.add_parser("web", help="Launch the TG Drive Web UI dashboard")
    p_web.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_web.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    p_web.add_argument("--mount", action="store_true", help="Also mount the Windows drive")
    p_web.add_argument("--drive", default=None, help="Drive letter when --mount is used (default: T:)")
    p_web.add_argument("--sync", action="store_true", help="Pull latest manifest from Telegram on startup")
    p_web.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    p_web.set_defaults(func=cmd_web)

    p_desktop = sub.add_parser("desktop", help="Launch the native TG Drive Desktop App (runs in tray when closed)")
    p_desktop.add_argument("--no-mount", action="store_true", help="Start desktop app without auto-mounting drive")
    p_desktop.add_argument("--hidden", action="store_true", help="Start minimized in system tray")
    p_desktop.set_defaults(func=cmd_desktop)

    p_ls = sub.add_parser("ls", help="List files in TG Drive index")
    p_ls.add_argument("path", nargs="?", default="/", help="Remote path (default: /)")
    p_ls.set_defaults(func=cmd_ls)

    p_put = sub.add_parser("put", help="Upload a local file or folder (folder as .zip bundle) to TG Drive")
    p_put.add_argument("local_path", help="Local file or folder path")
    p_put.add_argument("remote_path", nargs="?", default=None, help="Remote path (e.g. /docs/file.pdf or /Project)")
    p_put.set_defaults(func=cmd_put)

    p_pack = sub.add_parser("pack", help="Pack an existing TG Drive folder into a single Telegram .zip bundle")
    p_pack.add_argument("remote_folder", help="Remote folder path (e.g. /MyProject)")
    p_pack.set_defaults(func=cmd_pack)

    p_get = sub.add_parser("get", help="Download a file directly from TG Drive")
    p_get.add_argument("remote_path", help="Remote file path")
    p_get.add_argument("local_path", nargs="?", default=None, help="Destination path")
    p_get.set_defaults(func=cmd_get)

    p_sync = sub.add_parser("sync", help="Restore/sync file index from the private channel")
    p_sync.set_defaults(func=cmd_sync)

    p_status = sub.add_parser("status", help="Show TG Drive configuration and sync status")
    p_status.set_defaults(func=cmd_status)

    return parser

def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
