from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from build_tools.make_icon import generate_televault_ico

ROOT = Path(__file__).resolve().parent
DIST_DIR = ROOT / "dist"
BUILD_DIR = ROOT / "build"

EXCLUDES = [
    "torch",
    "torchvision",
    "torchaudio",
    "transformers",
    "onnxruntime",
    "vllm",
    "scipy",
    "numpy",
    "matplotlib",
    "cv2",
    "playwright",
    "selenium",
    "PyQt5",
    "PyQt6",
    "tkinter",
    "IPython",
    "jupyter",
    "pytest",
    "fastapi",
    "uvicorn",
    "starlette",
    "pydantic",
]

def _find_csc() -> Path:
    candidates = [
        Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
        Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
    ]
    for p in candidates:
        if p.exists():
            return p
    raise FileNotFoundError("Windows C# compiler (csc.exe) not found")


def _build_uninstaller(out_exe: Path, ico_path: Path) -> Path:
    csc = _find_csc()
    src = ROOT / "installer" / "uninstaller.cs"
    _run(
        [
            str(csc),
            "/nologo",
            "/optimize+",
            "/target:winexe",
            f"/win32icon:{ico_path}",
            f"/out:{out_exe}",
            "/reference:System.dll",
            "/reference:System.Drawing.dll",
            "/reference:System.Windows.Forms.dll",
            str(src),
        ]
    )
    return out_exe


def _run(cmd: list[str]) -> None:
    print(">", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(ROOT), check=True)

def main() -> int:
    setup_only = "--setup-only" in sys.argv
    ico_path = generate_televault_ico(ROOT / "build_tools" / "televault.ico")
    banner_path = ROOT / "tgdrive" / "desktop" / "assets" / "hero_banner.png"
    extra_data = ["--add-data", f"{ico_path};."]
    if banner_path.exists():
        extra_data.extend(["--add-data", f"{banner_path};tgdrive/desktop/assets"])

    app_dist = DIST_DIR / "TeleVault"
    payload_zip = ROOT / "build_tools" / "televault_payload.zip"

    pyinstaller_base = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--icon",
        str(ico_path),
    ]
    exclude_args: list[str] = []
    for mod in EXCLUDES:
        exclude_args.extend(["--exclude-module", mod])

    if not (setup_only and payload_zip.exists()):
        if app_dist.exists():
            shutil.rmtree(app_dist)
        _run(
            pyinstaller_base
            + [
                "--onedir",
                "--name",
                "TeleVault",
            ]
            + extra_data
            + [
                "--collect-all",
                "pythonnet",
                "--collect-all",
                "clr_loader",
                "--hidden-import",
                "telethon.tl.alltlobjects",
            ]
            + exclude_args
            + [str(ROOT / "tgdrive" / "desktop" / "main_exe.py")]
        )

        _build_uninstaller(app_dist / "Uninstall.exe", ico_path)

        if payload_zip.exists():
            payload_zip.unlink()
        with zipfile.ZipFile(payload_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for file_path in sorted(app_dist.rglob("*")):
                if file_path.is_file():
                    rel = file_path.relative_to(app_dist)
                    zf.write(file_path, arcname=rel.as_posix())
        print(f"Created payload: {payload_zip} ({payload_zip.stat().st_size / (1024*1024):.1f} MB)")

    _run(
        pyinstaller_base
        + [
            "--onefile",
            "--name",
            "Televault",
            "--add-data",
            f"{payload_zip};.",
            "--add-data",
            f"{ico_path};.",
        ]
        + exclude_args
        + [str(ROOT / "installer" / "setup_app.py")]
    )

    print("Build finished:")
    print("  App EXE      :", DIST_DIR / "TeleVault" / "TeleVault.exe")
    print("  Installer EXE:", DIST_DIR / "Televault.exe")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
