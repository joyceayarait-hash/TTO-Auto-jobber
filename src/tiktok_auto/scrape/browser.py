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


@contextmanager
def browser_or_reuse(
    external_page,
    user_data_dir: Path,
    start_url: str,
    timeout_ms: int,
    on_login_ready=lambda: None,
):
    """Yield a Playwright page, either NEW or REUSED.

    - external_page is None (CLI / single-stage GUI): open a fresh headed
      Chromium, fire on_login_ready once, close it on exit. (Original behavior.)
    - external_page given (GUI full pipeline): reuse it. The CALLER owns the
      browser lifecycle and has already handled login, so we neither close it
      nor fire on_login_ready — the page just gets navigated to start_url so
      each stage starts from a known location.

    This lets the full pipeline run scrape → process → invite in ONE browser
    with a SINGLE login, while keeping each business function independently
    callable from the CLI.
    """
    if external_page is not None:
        try:
            external_page.goto(start_url)
        except Exception:
            pass
        yield external_page
    else:
        with headed_chromium(user_data_dir, start_url, timeout_ms) as (_ctx, page):
            on_login_ready()
            yield page
