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


def _version_gt(a: str, b: str) -> bool:
    """True if version string `a` is newer than `b`. Compares numeric
    X.Y.Z parts; a plain release (1.0.0) beats a pre-release of the same
    numbers (1.0.0-rc1) because the suffix is ignored in the tuple and
    ties break toward 'no suffix = newer'."""
    def parse(v: str):
        head = v.split("-")[0].split("+")[0]
        nums = []
        for part in head.split("."):
            try:
                nums.append(int(part))
            except ValueError:
                nums.append(0)
        has_suffix = ("-" in v) or ("+" in v)
        return tuple(nums), (0 if has_suffix else 1)
    if not a:
        return False
    return parse(a) > parse(b)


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
        from .version import VERSION
        return VERSION

    def repo_url(self) -> str:
        """Public GitHub URL of this project (About page link)."""
        from .version import REPO
        return f"https://github.com/{REPO}"

    def open_url(self, url: str) -> dict:
        """Open a web URL in the user's default browser (About → repo/download)."""
        import webbrowser
        if not (str(url).startswith("http://") or str(url).startswith("https://")):
            return {"ok": False, "error": "invalid url"}
        try:
            webbrowser.open(url)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def check_updates(self) -> dict:
        """Compare local version with the latest GitHub Release tag.
        Pure stdlib (urllib) — no extra dependency. Returns enough for the
        About panel to show 'up to date' / 'new version available + link'."""
        import json as _json
        import urllib.request

        from .version import REPO as repo
        from .version import VERSION

        api = f"https://api.github.com/repos/{repo}/releases/latest"
        releases_page = f"https://github.com/{repo}/releases"
        try:
            req = urllib.request.Request(
                api,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "TikTokOneAuto",
                },
            )
            with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
                data = _json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return {"ok": True, "current": VERSION, "latest": None,
                        "update_available": False, "url": releases_page,
                        "note": "尚无发布版本"}
            return {"ok": False, "current": VERSION, "error": f"HTTP {exc.code}"}
        except Exception as exc:
            return {"ok": False, "current": VERSION, "error": f"网络错误: {exc}"}

        latest = str(data.get("tag_name") or "").lstrip("vV")
        url = data.get("html_url") or releases_page
        return {
            "ok": True,
            "current": VERSION,
            "latest": latest or "?",
            "update_available": _version_gt(latest, VERSION),
            "url": url,
            "note": (data.get("body") or "").strip()[:300],
        }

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

    # ----- configurable input/output paths (Settings → 数据) ---------------

    # Whitelisted keys users may repoint. kind drives the picker dialog.
    _PATH_KEYS = {
        "creators_db":        {"kind": "file", "label": "达人池表格 (creators.xlsx)"},
        "brand_grades":       {"kind": "file", "label": "品牌评级表格 (brand-grades.xlsx)"},
        "orders_dir":         {"kind": "dir",  "label": "抓取结果目录 (orders)"},
        "reviews_dir":        {"kind": "dir",  "label": "审核表导出目录 (reviews)"},
        "accepted_dir":       {"kind": "dir",  "label": "收集表输出目录 (accepted)"},
        "invite_reports_dir": {"kind": "dir",  "label": "邀请报告输出目录"},
    }

    def get_paths_config(self) -> dict:
        """Current paths config for the Settings 数据 tab."""
        from pathlib import Path as _P

        from tiktok_auto import config
        from tiktok_auto import paths as auto_paths

        try:
            cfg = config.load_runtime_config()
            paths_cfg = cfg.get("paths") or {}
            items = []
            for key, meta in self._PATH_KEYS.items():
                raw = str(paths_cfg.get(key) or "")
                resolved = str(auto_paths.resolve_from_root(raw)) if raw else ""
                items.append({
                    "key": key,
                    "label": meta["label"],
                    "kind": meta["kind"],
                    "value": raw,
                    "resolved": resolved,
                    "exists": bool(resolved) and _P(resolved).exists(),
                })
            return {"ok": True, "items": items,
                    "root": str(auto_paths.project_root())}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def pick_path(self, kind: str) -> dict:
        """Native picker: kind='file' → xlsx file, kind='dir' → folder."""
        import webview as _webview

        if self._window is None:
            return {"ok": False, "error": "window not ready"}
        try:
            if kind == "dir":
                result = self._window.create_file_dialog(_webview.FOLDER_DIALOG)
            else:
                result = self._window.create_file_dialog(
                    _webview.OPEN_DIALOG,
                    allow_multiple=False,
                    file_types=("Excel 工作簿 (*.xlsx)", "所有文件 (*.*)"),
                )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if not result:
            return {"ok": False, "cancelled": True}
        return {"ok": True, "path": str(result[0])}

    def set_path_config(self, key: str, value: str) -> dict:
        """Repoint one whitelisted path in config/runtime.yaml.

        Text-level line edit inside the `paths:` block — a full-file YAML
        rewrite would destroy all comments, which double as user docs.
        Takes effect on the next run (business code reloads cfg per run)."""
        import re

        from tiktok_auto import paths as auto_paths

        if key not in self._PATH_KEYS:
            return {"ok": False, "error": f"不允许修改的配置项: {key}"}
        value = str(value).strip()
        if not value:
            return {"ok": False, "error": "路径为空"}

        yaml_path = auto_paths.resolve_from_root("config/runtime.yaml")
        try:
            text = yaml_path.read_text(encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": f"读取 runtime.yaml 失败: {exc}"}

        # Windows paths need quoting; use SINGLE quotes — in YAML they
        # treat backslashes literally (double quotes would interpret \T
        # etc. as escape sequences and break parsing).
        needs_quote = any(ch in value for ch in (" ", "\\", "#", ":"))
        escaped = value.replace("'", "''")
        rendered = f"'{escaped}'" if needs_quote else value

        lines = text.splitlines(keepends=True)
        in_paths = False
        hit = False
        pattern = re.compile(
            rf"^(\s+{re.escape(key)}:\s*)([^#\n]*?)(\s*#.*)?(\r?\n)$"
        )
        for i, line in enumerate(lines):
            if re.match(r"^paths:\s*(#.*)?$", line):
                in_paths = True
                continue
            if in_paths and re.match(r"^\S", line):   # left the paths block
                break
            if in_paths:
                m = pattern.match(line)
                if m:
                    comment = m.group(3) or ""
                    lines[i] = f"{m.group(1)}{rendered}{comment}{m.group(4)}"
                    hit = True
                    break
        if not hit:
            return {"ok": False,
                    "error": f"runtime.yaml 的 paths 节里找不到 {key}"}

        try:
            yaml_path.write_text("".join(lines), encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": f"写入 runtime.yaml 失败: {exc}"}

        # sanity: reload to confirm the file still parses
        try:
            from tiktok_auto import config
            config.load_runtime_config()
        except Exception as exc:
            return {"ok": False,
                    "error": f"写入后配置解析失败(已写入,请检查): {exc}"}
        return {"ok": True, "key": key, "value": value}

    # ----- data readers (History / Pool takeovers) -------------------------

    def get_history(self, days: int = 30) -> dict:
        """Daily-grouped assignment history for the History takeover.
        Returns {ok, days: [{date, accepted, invited, projects: [...]}]}."""
        import sqlite3

        from tiktok_auto import config
        from tiktok_auto import paths as auto_paths

        try:
            cfg = config.load_runtime_config()
            db = auto_paths.resolve_from_root(
                (cfg.get("paths") or {}).get("history_db") or "data/history.sqlite"
            )
            if not db.exists():
                return {"ok": True, "days": []}

            conn = sqlite3.connect(str(db))
            try:
                rows = conn.execute(
                    "SELECT date(accepted_at) AS d, status, project_name "
                    "FROM assignments "
                    "WHERE accepted_at >= date('now', ?) "
                    "ORDER BY accepted_at DESC",
                    (f"-{int(days)} day",),
                ).fetchall()
            finally:
                conn.close()

            by_day: dict[str, dict] = {}
            accept_like = {"accepted", "matched", "matched_no_detail"}
            for d, status, pname in rows:
                day = by_day.setdefault(d, {
                    "date": d, "accepted": 0, "invited": 0,
                    "other": 0, "projects": [],
                })
                if status in accept_like:
                    day["accepted"] += 1
                    if pname and pname not in day["projects"]:
                        day["projects"].append(pname)
                elif status == "invited" or str(status).startswith("invited:"):
                    day["invited"] += 1
                else:
                    day["other"] += 1
            return {"ok": True, "days": list(by_day.values())}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_creator_pool(self) -> dict:
        """creators.xlsx grouped by country for the Pool takeover."""
        from tiktok_auto import config
        from tiktok_auto import paths as auto_paths
        from tiktok_auto.match import load_creator_pool

        try:
            cfg = config.load_runtime_config()
            creators_xlsx = auto_paths.resolve_from_root(
                (cfg.get("paths") or {}).get("creators_db") or "data/creators.xlsx"
            )
            sheet_to_country = (cfg.get("invite") or {}).get("creator_sheets") or {}
            pool = load_creator_pool(creators_xlsx, sheet_to_country)
            return {"ok": True, "pool": {
                country: [
                    {
                        "handle": c.handle,
                        "user_id": c.user_id,
                        "credit": c.credit_score,
                        "followers": c.followers_raw,
                        "tags": sorted(c.tags),
                    }
                    for c in creators
                ]
                for country, creators in pool.items()
            }}
        except FileNotFoundError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ----- M5 fill (Tracking page) ----------------------------------------

    def pick_tracking_file(self) -> dict:
        """Native OS file dialog → pick the user's tracking xlsx.
        Remembers the choice in data/.gui-state.json for next time."""
        import webview as _webview

        if self._window is None:
            return {"ok": False, "error": "window not ready"}
        try:
            result = self._window.create_file_dialog(
                _webview.OPEN_DIALOG,
                allow_multiple=False,
                file_types=("Excel 工作簿 (*.xlsx)", "所有文件 (*.*)"),
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if not result:
            return {"ok": False, "cancelled": True}
        path = str(result[0])
        self._save_gui_state({"tracking_xlsx": path})
        return {"ok": True, "path": path}

    def get_saved_tracking_file(self) -> dict:
        """Last-used tracking xlsx path (if it still exists)."""
        from pathlib import Path as _P
        state = self._load_gui_state()
        path = state.get("tracking_xlsx") or ""
        if path and _P(path).exists():
            return {"ok": True, "path": path}
        return {"ok": False}

    def fill_dry_run(self, tracking_path: str) -> dict:
        return self._run_fill(tracking_path, confirm=False)

    def fill_confirm(self, tracking_path: str) -> dict:
        return self._run_fill(tracking_path, confirm=True)

    def _run_fill(self, tracking_path: str, confirm: bool) -> dict:
        """Shared fill runner. Synchronous — local xlsx merge takes <2s.
        Auto-picks the latest data/accepted/*-accepted.xlsx as source."""
        from pathlib import Path as _P

        from tiktok_auto import config, io_excel
        from tiktok_auto import paths as auto_paths

        tracking = _P(tracking_path)
        if not tracking.exists():
            return {"ok": False, "error": f"跟踪表不存在: {tracking}"}

        try:
            cfg = config.load_runtime_config()
            accepted_dir = auto_paths.resolve_from_root(
                (cfg.get("paths") or {}).get("accepted_dir") or "data/accepted"
            )
            candidates = sorted(accepted_dir.glob("*-accepted.xlsx"))
            if not candidates:
                return {"ok": False,
                        "error": f"{accepted_dir} 下没有收集表 — 先跑一次工作流"}
            collection = candidates[-1]

            # Foolproof: reject picking the tool's own collection xlsx (or
            # anything inside data/) as the "tracking sheet" — the flow is
            # collection → YOUR tracking sheet, not the other way round.
            data_root = auto_paths.resolve_from_root("data")
            try:
                inside_data = tracking.resolve().is_relative_to(data_root.resolve())
            except AttributeError:
                inside_data = str(tracking.resolve()).startswith(str(data_root.resolve()))
            if inside_data:
                return {"ok": False, "error": (
                    "你选择的文件在工具的 data 目录里(看起来是收集表本身)。"
                    "请选择你自己维护的跟踪表 xlsx —— 含「项目名称 / 邀请日期 / "
                    "品牌名称」等列的那张表。"
                )}

            logs: list[str] = []
            report = io_excel.fill_tracking_sheet(
                collection, tracking, cfg,
                dry_run=not confirm,
                on_progress=logs.append,
            )
            return {
                "ok": True,
                "dry_run": not confirm,
                "collection": collection.name,
                "updated": report.updated,
                "added": report.added,
                "skipped_no_id": report.skipped_no_id,
                "backup_path": str(report.backup_path) if report.backup_path else "",
                "warnings": report.warnings[:20],
                "rows": report.rows[:200],
                "logs": logs[-10:],
            }
        except io_excel.FillError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:
            return {"ok": False, "error": f"意外错误: {exc}"}

    # ----- tiny GUI state store (data/.gui-state.json) ---------------------

    def _gui_state_path(self):
        from tiktok_auto import paths as auto_paths
        return auto_paths.resolve_from_root("data/.gui-state.json")

    def _load_gui_state(self) -> dict:
        import json as _json
        try:
            return _json.loads(self._gui_state_path().read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_gui_state(self, patch: dict) -> None:
        import json as _json
        state = self._load_gui_state()
        state.update(patch)
        try:
            p = self._gui_state_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(
                _json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8",
            )
        except Exception:
            pass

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
