from __future__ import annotations

import pytest

from tiktok_auto.config import ConfigError
from tiktok_auto.scrape.regions import (
    parse_region_slug,
    resolve_region_urls,
    slug_index,
)

# ---------- parse_region_slug ----------

@pytest.mark.parametrize("url,expected", [
    ("https://x.com/?region=us_ttp", "us_ttp"),
    ("https://x.com/path?region=eu_ttp&filter=foo", "eu_ttp"),
    ("https://x.com/path?filter=foo&region=row", "row"),
    ("https://x.com/", ""),
    ("", ""),
    ("https://x.com/path?region=ja-jp-1", "ja-jp-1"),  # hyphens kept
])
def test_parse_region_slug(url, expected):
    assert parse_region_slug(url) == expected


# ---------- resolve_region_urls ----------

def test_resolve_uses_regions_when_present():
    cfg = {
        "scrape": {
            "start_url": "https://x.com/?region=us_ttp",
            "regions": {
                "美区": "https://x.com/?region=us_ttp",
                "欧洲": "https://x.com/?region=eu_ttp",
                "其他": "https://x.com/?region=row",
            },
        },
    }
    out = resolve_region_urls(cfg)
    assert list(out.keys()) == ["美区", "欧洲", "其他"]
    assert out["欧洲"].endswith("region=eu_ttp")


def test_resolve_falls_back_to_start_url_when_regions_empty():
    cfg = {
        "scrape": {
            "start_url": "https://x.com/?region=us_ttp",
            "regions": {},
        },
    }
    out = resolve_region_urls(cfg)
    # Single-region back-compat: keyed by slug
    assert out == {"us_ttp": "https://x.com/?region=us_ttp"}


def test_resolve_drops_blank_region_values():
    cfg = {
        "scrape": {
            "start_url": "https://x.com/?region=us_ttp",
            "regions": {
                "美区": "https://x.com/?region=us_ttp",
                "欧洲": "",   # not filled in yet
                "其他": "   ",  # whitespace only
            },
        },
    }
    out = resolve_region_urls(cfg)
    assert list(out.keys()) == ["美区"]


def test_resolve_raises_when_nothing_configured():
    cfg = {"scrape": {}}
    with pytest.raises(ConfigError):
        resolve_region_urls(cfg)


# ---------- slug_index ----------

def test_slug_index_inverts_to_slug_keyed():
    cfg = {
        "scrape": {
            "regions": {
                "美区": "https://x.com/?region=us_ttp",
                "欧洲": "https://x.com/?region=eu_ttp",
            },
        },
    }
    idx = slug_index(cfg)
    assert idx == {
        "us_ttp": ("美区", "https://x.com/?region=us_ttp"),
        "eu_ttp": ("欧洲", "https://x.com/?region=eu_ttp"),
    }
