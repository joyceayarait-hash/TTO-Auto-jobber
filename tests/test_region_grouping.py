"""Multi-region grouping: accept._group_reviewed_by_region + invite._group_plans_by_region."""
from __future__ import annotations

from tiktok_auto.match import InvitePlan, PoolCreator
from tiktok_auto.models import ReviewedOrder
from tiktok_auto.scrape.accept import _group_reviewed_by_region
from tiktok_auto.scrape.invite import _group_plans_by_region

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


# ---------- invite ----------

def _plan(name: str, region_slug: str = "", country: str = "美国") -> InvitePlan:
    return InvitePlan(
        project_id=name,
        project_name=name,
        region_country=country,
        ai_category="游戏",
        quota_remaining=1,
        region_slug=region_slug,
        preferred=[PoolCreator(
            handle=name.lower(), user_id=name, region_country=country,
            tags=frozenset({"游戏"}),
        )],
    )


def test_group_plans_by_explicit_region_slug():
    ps = [
        _plan("US1", "us_ttp"),
        _plan("EU1", "eu_ttp"),
        _plan("US2", "us_ttp"),
        _plan("ROW1", "row"),
    ]
    out = _group_plans_by_region(ps, SLUG_MAP)
    names_by_slug = {slug: [p.project_name for p in plans]
                     for _d, _u, slug, plans in out}
    assert names_by_slug == {
        "us_ttp": ["US1", "US2"],
        "eu_ttp": ["EU1"],
        "row":    ["ROW1"],
    }


def test_group_plans_missing_slug_falls_back_to_first():
    ps = [_plan("X", "")]
    out = _group_plans_by_region(ps, SLUG_MAP)
    first = next(plans for _d, _u, slug, plans in out if slug == "us_ttp")
    assert [p.project_name for p in first] == ["X"]


def test_group_plans_unknown_slug_falls_back():
    ps = [_plan("X", "wat")]
    out = _group_plans_by_region(ps, SLUG_MAP)
    first = next(plans for _d, _u, slug, plans in out if slug == "us_ttp")
    assert [p.project_name for p in first] == ["X"]
