"""
Shared region-URL resolution for multi-region scrape / accept / invite.

TikTok One groups projects into a few regions identified by a URL query slug
(us_ttp / eu_ttp / row / etc). One run of the tool iterates all configured
regions in the same browser session so the user only has to log in once.
"""
from __future__ import annotations

import re

from ..config import require_str

_REGION_QUERY_RE = re.compile(r"[?&]region=([a-zA-Z0-9_-]+)")


def parse_region_slug(url: str) -> str:
    """Return e.g. 'us_ttp' for any URL with '?region=us_ttp'; '' if absent."""
    if not url:
        return ""
    m = _REGION_QUERY_RE.search(url)
    return m.group(1) if m else ""


def resolve_region_urls(cfg: dict) -> dict[str, str]:
    """
    {display_name: url} for every region to operate on. Prefers
    `scrape.regions:` (multi-region); falls back to `scrape.start_url`
    for back-compat single-region installs.
    """
    scrape_cfg = cfg.get("scrape") or {}
    regions = scrape_cfg.get("regions") or {}
    out = {str(k): str(v).strip() for k, v in regions.items() if str(v).strip()}
    if out:
        return out
    start_url = require_str(cfg, "scrape", "start_url")
    slug = parse_region_slug(start_url) or "default"
    return {slug: start_url}


def slug_index(cfg: dict) -> dict[str, tuple[str, str]]:
    """
    Inverse view of resolve_region_urls(): {slug: (display_name, url)}.
    Use this when grouping work by region slug (e.g. reviewed orders carrying
    a region tag that needs to be navigated to).
    """
    out: dict[str, tuple[str, str]] = {}
    for display, url in resolve_region_urls(cfg).items():
        slug = parse_region_slug(url) or display
        out[slug] = (display, url)
    return out
