"""TikTok One Auto — desktop GUI layer.

The `src/tiktok_auto/` package contains all business logic (scrape, accept,
invite, fill, etc.) exposed via callback-style functions.  This `gui/` package
wraps that library in a PyWebView desktop window so non-technical users get a
real Windows software experience instead of a CLI menu.

Entry point: `gui.app:main` (also exposed via the `tiktok-gui` console script).
"""
