from __future__ import annotations

import sys

from tgdrive.desktop.app import run_desktop_app

if __name__ == "__main__":
    hidden = "--hidden" in sys.argv
    no_mount = "--no-mount" in sys.argv
    raise SystemExit(run_desktop_app(auto_mount=not no_mount, start_hidden=hidden))
