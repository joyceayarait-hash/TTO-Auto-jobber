"""JS ↔ Python bridge for PyWebView.

Methods on the `Api` class become available as `window.pywebview.api.<name>()`
from the JavaScript side.  Keep them SHORT — long work must be queued onto
worker threads (see gui/worker.py, added in G.2b).  Long-running expose'd
methods block PyWebView's event loop and freeze the UI.

Convention:
- read methods return JSON-serializable dicts/lists immediately
- write methods enqueue work and return {"queued": True}
- progress/results are pushed back via `window.bus.emit(...)` from Python
"""
from __future__ import annotations

import sys
import threading
from datetime import datetime
from typing import Any

from . import worker


class Api:
    """Exposed to JavaScript as window.pywebview.api.*"""

    def __init__(self) -> None:
        self._window = None  # set by app.main after window is created
        self._lock = threading.Lock()

    def _bind_window(self, window) -> None:
        self._window = window
        worker.bind_window(window)

    # ----- diagnostics ---------------------------------------------------

    def ping(self) -> dict[str, Any]:
        """Round-trip sanity check. JS calls api.ping() → expects pong."""
        return {
            "pong": True,
            "ts": datetime.now().isoformat(timespec="seconds"),
            "python": sys.version.split()[0],
            "platform": sys.platform,
        }

    def app_version(self) -> str:
        # TODO: read from pyproject.toml at build time
        return "0.6.0"

    # ----- frameless window controls (replacing native title bar) --------

    def window_minimize(self) -> None:
        if self._window is not None:
            self._window.minimize()

    def window_toggle_maximize(self) -> dict[str, bool]:
        """Toggle maximize / restore. Returns the resulting state so JS can
        swap the icon (square ↔ restore-down) without guessing."""
        if self._window is None:
            return {"maximized": False}
        try:
            is_max = bool(getattr(self._window, "_is_maximized", False))
            if is_max:
                self._window.restore()
                new_state = False
            else:
                self._window.maximize()
                new_state = True
            self._window._is_maximized = new_state
            return {"maximized": new_state}
        except Exception:
            return {"maximized": False}

    def window_close(self) -> None:
        if self._window is not None:
            self._window.destroy()

    # ----- workflow control (worker thread) ------------------------------

    def run_scrape(self) -> dict:
        """Start just the SCRAPE stage (debug/single-stage)."""
        return worker.start_scrape()

    def run_full_pipeline(self) -> dict:
        """Start the FULL pipeline: scrape → review → process → invite."""
        return worker.start_full_pipeline()

    def run_invite_only(self) -> dict:
        """Run ONLY the invite stage for today's already-accepted projects
        (resume point when the pipeline was interrupted after process)."""
        return worker.start_invite_only()

    def confirm_login(self) -> dict:
        return worker.confirm_login()

    def confirm_manual(self) -> dict:
        return worker.confirm_manual()

    def submit_review(self, decisions: list) -> dict:
        """Called from the review page when user clicks 确认提交.
        decisions: list of 'accept' | 'reject' | 'skip' indexed by row."""
        return worker.submit_review(decisions)

    def cancel_run(self) -> dict:
        return worker.cancel_run()

    def is_running(self) -> bool:
        return worker.is_running()

    # ----- filesystem helpers ---------------------------------------------

    def open_path(self, path: str) -> dict:
        """Open a folder in Explorer (or select a file in its folder).
        Used by every clickable local path in the UI."""
        import os
        import subprocess
        from pathlib import Path as _P

        from tiktok_auto import paths as auto_paths

        p = _P(path)
        if not p.is_absolute():
            p = auto_paths.resolve_from_root(str(path))
        if not p.exists():
            return {"ok": False, "error": f"路径不存在: {p}"}
        try:
            if sys.platform == "win32":
                if p.is_file():
                    # open Explorer with the file pre-selected
                    subprocess.Popen(["explorer", "/select,", str(p)])
                else:
                    os.startfile(str(p))  # noqa: S606
            else:
                subprocess.Popen(["xdg-open", str(p if p.is_dir() else p.parent)])
            return {"ok": True, "path": str(p)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def pack_logs(self) -> dict:
        """Zip recent logs + snapshots + runtime.yaml into a diagnostics
        bundle the user can send for debugging. Returns the zip path."""
        import zipfile
        from datetime import datetime as _dt

        from tiktok_auto import paths as auto_paths

        try:
            data_dir = auto_paths.resolve_from_root("data")
            out_dir = data_dir / "diagnostics"
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = _dt.now().strftime("%Y%m%d-%H%M%S")
            zip_path = out_dir / f"diagnostics-{stamp}.zip"

            collected = 0
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                # most recent 5 run logs
                logs_dir = data_dir / "logs"
                if logs_dir.is_dir():
                    logs = sorted(logs_dir.glob("*.log"),
                                  key=lambda f: f.stat().st_mtime, reverse=True)
                    for f in logs[:5]:
                        zf.write(f, f"logs/{f.name}")
                        collected += 1
                # most recent 5 devtools snapshots
                snap_dir = data_dir / ".devtools-snapshots"
                if snap_dir.is_dir():
                    snaps = sorted(snap_dir.glob("*"),
                                   key=lambda f: f.stat().st_mtime, reverse=True)
                    for f in snaps[:5]:
                        if f.is_file():
                            zf.write(f, f"snapshots/{f.name}")
                            collected += 1
                # runtime config (no secrets — secrets.yaml deliberately excluded)
                cfg = auto_paths.resolve_from_root("config/runtime.yaml")
                if cfg.exists():
                    zf.write(cfg, "config/runtime.yaml")
                    collected += 1

            return {"ok": True, "path": str(zip_path), "files": collected}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
