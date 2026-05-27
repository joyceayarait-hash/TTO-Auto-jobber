from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path


@contextmanager
def headed_chromium(user_data_dir: Path, start_url: str, timeout_ms: int = 30_000):
    from playwright.sync_api import sync_playwright

    user_data_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(user_data_dir),
            headless=False,
            viewport={"width": 1440, "height": 900},
        )
        ctx.set_default_timeout(timeout_ms)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(start_url)
        try:
            yield ctx, page
        finally:
            try:
                ctx.close()
            except Exception:
                pass
