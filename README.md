# TeleVault

Mount a private Telegram channel as a local Windows drive (`T:\`) with a PySide6 desktop app, background system tray, and optional browser dashboard.

**[Download Televault.exe (Latest Release)](https://github.com/qdexv/televault/releases/latest/download/Televault.exe)** · [All Releases](https://github.com/qdexv/televault/releases)

TeleVault connects directly to Telegram using your own `api_id`, `api_hash`, and Telegram account—no bot tokens or external servers needed.

![TeleVault Desktop](docs/screenshots/desktop.png)

## Features

- **Real Windows drive mount**: Uses WinFsp (`winfsp-msil.dll` via `pythonnet`) so `T:\` appears under *This PC -> Devices and drives* and works with Windows Explorer and any local tool.
- **Automatic private channel**: Creates or reconnects a private Telegram broadcast channel (`TeleVault`) on first login.
- **Zip storage on Telegram, normal files & folders on PC**:
  - Single files can be stored as `.zip` on Telegram while showing and opening normally on `T:\`.
  - Folders dropped into TeleVault or uploaded via **Upload Folder** are packed into one `.zip` message on Telegram while appearing as a standard folder tree locally.
  - Files larger than 1,900 MiB are split into parts automatically and reassembled on read.
- **Zero-cache auto-clean**: Temporary staging files are deleted automatically right after upload or read finishes, with an optional staging path setting (such as `D:\TeleVaultCache`).
- **Fast parallel transfers**: Uses Python's bundled OpenSSL `libcrypto-3.dll` (`AES_ige_encrypt`) and a pool of parallel `MTProtoSender` sockets for concurrent multi-chunk uploads and downloads.
- **Desktop workspace & background tray**: Includes `My vault` (quick-access folder cards, storage summary banner, and drag-and-drop table), `Recent` files, live `Transfers`, and `Activity Logs`. Closing or minimizing hides it to the Windows System Tray while keeping `T:\` mounted and transfers active.
- **File IDs & SHA-256 search**: Every item gets a `TG-xxxxxx` ID and SHA-256 hash so you can search instantly by filename, `TG-` ID, SHA-256 prefix, or Telegram `#msg` ID.

## First-Time Setup & Installer

![TeleVault Installer](docs/screenshots/installer.png)

![TeleVault Setup Wizard](docs/screenshots/setup-wizard.png)

1. Run `Televault.exe` (accept the license agreement, choose an install folder, and check WinFsp installation if not already installed).
2. On first launch, the setup wizard guides you through:
   - Checking the WinFsp driver.
   - Getting your `api_id` and `api_hash` from [my.telegram.org](https://my.telegram.org).
   - Signing in with your phone number, login code, and optional 2FA password.
   - Picking your drive letter, temp staging folder, and `.zip` / zero-cache preferences.
3. A 4-step walkthrough opens right after setup (reopenable anytime from **Guide** or the tray menu).
4. To uninstall later, use **Installed apps** in Windows Settings or run `Uninstall.exe` in the install folder (choose whether to keep or remove your saved Telegram session and local index; supports `/S` for silent uninstall).

## Running from Source

Requires **Python 3.11+** on Windows and **WinFsp** installed (`C:\Program Files (x86)\WinFsp\bin\winfsp-msil.dll`).

```powershell
pip install -e .
```

Launch the desktop app (with tray):

```powershell
python -m tgdrive desktop
```

Or use the CLI / Web UI directly:

```powershell
python -m tgdrive login
python -m tgdrive mount --drive T:
python -m tgdrive web --mount --port 8765
python -m tgdrive put ./my-folder /my-folder
python -m tgdrive get /my-folder/file.txt ./file.txt
python -m tgdrive sync
python -m tgdrive status
```

## Building the Windows Installer

Builds `dist\TeleVault\TeleVault.exe`, `dist\TeleVault\Uninstall.exe`, and the standalone `dist\Televault.exe` installer using PyInstaller and the Windows C# compiler (`csc.exe`):

```powershell
python build_installer.py
```

To rebuild only `Televault.exe` after installer UI changes:

```powershell
python build_installer.py --setup-only
```

## Tests

```powershell
python -m pytest -v
```
