"""GUI-specific paths.

In development we run from the project tree (gui/web/index.html etc.).
In production (PyInstaller .exe) the assets ship under sys._MEIPASS.

User-writable data (settings, logs, sqlite) lives in %APPDATA%\\TikTokOneAuto
on Windows, so an uninstall / reinstall doesn't nuke the user's history.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def _is_frozen() -> bool:
    """True when running inside a PyInstaller bundle."""
    return getattr(sys, "frozen", False)


def app_root() -> Path:
    """Directory containing bundled read-only resources (web assets, prompts)."""
    if _is_frozen():
        # PyInstaller drops resources next to the exe (one-folder) or in _MEIPASS (one-file)
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    # dev: walk up from this file → repo root
    return Path(__file__).resolve().parent.parent


def web_dir() -> Path:
    """gui/web/ — the HTML/CSS/JS that PyWebView loads."""
    if _is_frozen():
        return app_root() / "gui" / "web"
    return app_root() / "gui" / "web"


def index_html() -> Path:
    return web_dir() / "index.html"


def user_data_root() -> Path:
    """User-writable root. %APPDATA%\\TikTokOneAuto on Windows,
    ~/Library/Application Support/TikTokOneAuto on macOS,
    ~/.local/share/TikTokOneAuto on Linux."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    root = base / "TikTokOneAuto"
    root.mkdir(parents=True, exist_ok=True)
    return root


def user_settings_path() -> Path:
    return user_data_root() / "settings.yaml"


def user_data_dir() -> Path:
    """Where collection xlsx, accepted/, reviews/, logs/, etc. live in prod.
    In dev we keep the existing ./data/ layout to avoid migrating now."""
    if _is_frozen():
        d = user_data_root() / "data"
    else:
        d = app_root() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d
