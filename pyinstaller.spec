# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec — TikTok One Auto desktop build (one-folder).

Build:  scripts\\build-exe.bat   (→ dist/TikTokOneAuto/)

Layout decisions:
- ONE-FOLDER mode: fast startup, debuggable, and the Playwright driver
  (node.exe + cli) stays a real file we can subprocess for first-run
  `install chromium` (see gui/bootstrap.py).
- config/ + data/ are NOT bundled into _internal — they're copied NEXT TO
  the exe by build-exe.bat so users can edit configs and keep data across
  upgrades (src/tiktok_auto/paths.py resolves root = exe dir when frozen).
- Chromium itself is NOT bundled (~150MB, license/size): first run downloads
  it to %LOCALAPPDATA%/ms-playwright via the bundled driver.
"""
from PyInstaller.utils.hooks import collect_all

datas = []
binaries = []
hiddenimports = []

# webview (pywebview) — needs its js/lib payload
for pkg in ("webview", "playwright"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

# our web frontend (html/css/js/fonts/icons)
datas += [("gui/web", "gui/web")]

# LLM prompt templates ship read-only inside the bundle as a fallback;
# the editable copies live in config/ next to the exe.
datas += [("config/prompts", "config_default/prompts")]

hiddenimports += [
    "tiktok_auto",
    "deep_translator",
    "anthropic",
    "openai",
    "openpyxl",
    "pandas",
    "yaml",
]

a = Analysis(
    # launcher (NOT gui/app.py directly): gui/* uses relative imports,
    # which only resolve when gui.app is imported as a package module.
    ["gui_launcher.py"],
    pathex=[".", "src"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "PyQt5", "PySide6", "IPython"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TikTokOneAuto",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,           # GUI app — no console window
    icon=None,                # TODO: user-provided .ico (G.4b)
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="TikTokOneAuto",
)
