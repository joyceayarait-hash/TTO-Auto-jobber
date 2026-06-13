"""First-run bootstrap: make sure Playwright's Chromium is installed.

Packaged (.exe) machines won't have run `playwright install`, so on startup
we check the default browser cache (%LOCALAPPDATA%/ms-playwright) and, if no
chromium build is present, run the bundled Playwright driver CLI to download
one (~150 MB, one time). A native MessageBox keeps the user informed because
the WebView window doesn't exist yet at this point.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def _browsers_dir() -> Path:
    env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env and env != "0":
        return Path(env)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        return base / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def ensure_browsers_path_env() -> None:
    """Pin PLAYWRIGHT_BROWSERS_PATH to the shared cache.

    Playwright's Python driver launcher does this in frozen builds:
        if sys.frozen and not PLAYWRIGHT_BROWSERS_PATH: use "0" (hermetic)
    → it then looks for browsers INSIDE _internal/playwright/.local-browsers,
    which we deliberately don't bundle. Setting the env var explicitly
    (before any playwright launch) restores the normal shared location
    (%LOCALAPPDATA%/ms-playwright), which is also where ensure_chromium()
    checks/installs."""
    if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_browsers_dir())


def chromium_present() -> bool:
    d = _browsers_dir()
    if not d.is_dir():
        return False
    return any(p.name.startswith("chromium") for p in d.iterdir() if p.is_dir())


def _msgbox(text: str, title: str = "TikTok One Auto", flags: int = 0x40) -> int:
    """Native Win32 MessageBox (works before any webview exists)."""
    if sys.platform != "win32":
        print(f"[{title}] {text}")
        return 1
    import ctypes
    return ctypes.windll.user32.MessageBoxW(0, text, title, flags)


def _driver_cli() -> list[str]:
    """Command that invokes the Playwright CLI in this environment."""
    if getattr(sys, "frozen", False):
        # PyInstaller: playwright package (incl. driver/node) is collected
        # into _internal/playwright. Use its driver CLI directly.
        pkg = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "playwright"
        suffix = ".cmd" if sys.platform == "win32" else ".sh"
        cli = pkg / "driver" / f"playwright{suffix}"
        return [str(cli)]
    return [sys.executable, "-m", "playwright"]


def ensure_chromium() -> bool:
    """Return True when Chromium is available (installing it if needed)."""
    if chromium_present():
        return True

    # MB_OKCANCEL(0x01) | MB_ICONINFORMATION(0x40); 1 = OK
    choice = _msgbox(
        "首次运行需要下载浏览器组件(约 150 MB)。\n\n"
        "点击「确定」开始下载 — 会出现一个黑色窗口显示进度,\n"
        "下载完成后程序自动继续。",
        flags=0x41,
    )
    if choice != 1:
        return False

    cmd = [*_driver_cli(), "install", "chromium"]
    try:
        result = subprocess.run(cmd, check=False)
    except OSError as exc:
        _msgbox(f"启动下载器失败:{exc}", flags=0x10)  # MB_ICONERROR
        return False

    if result.returncode != 0 or not chromium_present():
        _msgbox(
            "浏览器组件下载未完成。\n请检查网络后重新打开程序。",
            flags=0x10,
        )
        return False
    return True
