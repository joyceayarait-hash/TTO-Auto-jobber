"""PyWebView entry point — opens the frameless TikTok One Auto window.

Run via:
    uv run tiktok-gui
or:
    uv run python -m gui.app

The window loads gui/web/index.html (the same mockup you've been previewing
in Chrome), exposes the Api class via window.pywebview.api, and routes the
custom title-bar controls (min/max/close) to native window operations.
"""
from __future__ import annotations

import sys

import webview

from . import paths
from .bridge import Api


def _on_window_loaded(window) -> None:
    """Called once when the page finishes loading.
    Set up Py→JS pushes here. For G.2a there's nothing to push yet."""
    # Tell the page we're running inside PyWebView (so it can hide the
    # Ctrl+R 'cache buster' hint, switch to real native dialogs, etc.).
    try:
        window.evaluate_js("window.__inPyWebView = true;")
    except Exception:
        pass


def main() -> int:
    # Pin the browser cache location BEFORE anything touches playwright —
    # frozen builds otherwise default to a bundled .local-browsers dir that
    # doesn't exist. Then first-run: install Chromium if missing.
    from .bootstrap import ensure_browsers_path_env, ensure_chromium
    ensure_browsers_path_env()
    if not ensure_chromium():
        return 1

    api = Api()

    window = webview.create_window(
        title="TikTok One Auto",
        url=str(paths.index_html()),
        js_api=api,
        width=1200,
        height=780,
        min_size=(960, 640),
        frameless=True,
        # easy_drag=False because we declare the drag region explicitly via
        # the `pywebview-drag-region` class on .topbar (see index.html).
        easy_drag=False,
        background_color="#0E0E12",
        # text selection ON so users can copy log lines / paths.
        # Chrome areas (topbar/rail/statusbar) opt out via CSS user-select.
        text_select=True,
        zoomable=False,
    )
    api._bind_window(window)

    def _after_loaded() -> None:
        _on_window_loaded(window)

    window.events.loaded += _after_loaded

    # gui=edgechromium is the WebView2 backend on Windows — required for
    # backdrop-filter, modern CSS, and acceptable rendering quality.
    # On non-Windows we fall back to the OS default (CEF / WebKit / Gtk).
    gui_backend = "edgechromium" if sys.platform == "win32" else None

    webview.start(gui=gui_backend, debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
