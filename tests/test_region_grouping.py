"""Multi-region grouping for accept (M3). Invite no longer groups by region —
M4 navigates per-project via captured project_url."""
from __future__ import annotations

from tiktok_auto.models import ReviewedOrder
from tiktok_auto.scrape.accept import _group_reviewed_by_region

SLUG_MAP = {
    "us_ttp": ("美区", "https://x.com/?region=us_ttp"),
    "eu_ttp": ("欧洲", "https://x.com/?region=eu_ttp"),
    "row":    ("其他", "https://x.com/?region=row"),
}


def _ro(name: str, region: str | None) -> ReviewedOrder:
    raw = {"项目名": name}
    if region is not None:
        raw["region"] = region
    return ReviewedOrder(project_name=name, brand="B", decision="accept", raw=raw)


# ---------- accept ----------

def test_group_reviewed_by_explicit_region():
    rs = [
        _ro("A", "us_ttp"),
        _ro("B", "eu_ttp"),
        _ro("C", "us_ttp"),
        _ro("D", "row"),
    ]
    out = _group_reviewed_by_region(rs, SLUG_MAP)
    assert [(d, s, [r.project_name for r in rows]) for d, _u, s, rows in out] == [
        ("美区", "us_ttp", ["A", "C"]),
        ("欧洲", "eu_ttp", ["B"]),
        ("其他", "row", ["D"]),
    ]


def test_group_reviewed_missing_region_falls_back_to_first():
    """Pre-multi-region review xlsx has no 'region' column → all rows go to first slug."""
    rs = [_ro("A", None), _ro("B", "")]
    out = _group_reviewed_by_region(rs, SLUG_MAP)
    # First region (us_ttp) absorbs both
    first_rows = next(rows for _d, _u, slug, rows in out if slug == "us_ttp")
    assert [r.project_name for r in first_rows] == ["A", "B"]


def test_group_reviewed_unknown_region_falls_back_to_first():
    rs = [_ro("A", "made_up_region")]
    out = _group_reviewed_by_region(rs, SLUG_MAP)
    first_rows = next(rows for _d, _u, slug, rows in out if slug == "us_ttp")
    assert [r.project_name for r in first_rows] == ["A"]


def test_group_reviewed_preserves_slug_map_order():
    """Empty regions still appear (with empty list) so caller can skip cleanly."""
    rs = [_ro("only_us", "us_ttp")]
    out = _group_reviewed_by_region(rs, SLUG_MAP)
    assert [slug for _d, _u, slug, _rows in out] == ["us_ttp", "eu_ttp", "row"]
    counts = {slug: len(rows) for _d, _u, slug, rows in out}
    assert counts == {"us_ttp": 1, "eu_ttp": 0, "row": 0}


def test_group_reviewed_empty_slug_map_returns_empty():
    assert _group_reviewed_by_region([_ro("A", "us_ttp")], {}) == []
