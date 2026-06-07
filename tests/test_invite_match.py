from __future__ import annotations

import openpyxl
import pytest

from tiktok_auto.match import (
    PoolCreator,
    load_creator_pool,
    normalize_category_tags,
    plan_invites_for_project,
)

# ---------- normalize_category_tags ----------

@pytest.mark.parametrize("raw,expected", [
    ("游戏类", {"游戏"}),
    ("App类/游戏类", {"app", "游戏"}),
    ("APP类/游戏类", {"app", "游戏"}),
    ("app类/游戏类", {"app", "游戏"}),
    ("App类/生活类", {"app", "生活"}),
    ("APP类/生活服务类/在线交友", {"app", "生活服务", "在线交友"}),
    ("生活类/App类", {"app", "生活"}),
    ("游戏应用类", {"游戏应用"}),
    ("游戏", {"游戏"}),
    ("唱歌类", {"唱歌"}),
    ("植物养护类", {"植物养护"}),
    ("美容护理、生活方式与休闲、商品信息与测评", {"美容护理", "生活方式与休闲", "商品信息与测评"}),
    ("", set()),
    (None, set()),
    ("   ", set()),
])
def test_normalize_category_tags(raw, expected):
    assert normalize_category_tags(raw) == expected


# ---------- plan_invites_for_project ----------

def _creator(
    handle: str, tags_str: str, user_id: str | None = None, credit: int = 90
) -> PoolCreator:
    return PoolCreator(
        handle=handle,
        user_id=user_id or f"id_{handle}",
        region_country="美国",
        tags=normalize_category_tags(tags_str),
        credit_score=credit,
    )


CFG_INVITE = {
    "ai_to_preferred_tags": {
        "游戏": ["游戏"],
        "生活/工具": ["生活"],
    },
    "fallback_to_any": True,
}


def test_plan_preferred_only_when_enough():
    """Pool returns FULL ranked lists (not sliced at quota) — invite.py is
    the one that stops at quota_remaining. This lets invite.py keep trying
    more pool candidates when 'creator_not_found' happens on TikTok."""
    pool = [
        _creator("gamer_a", "游戏类", credit=99),
        _creator("gamer_b", "App类/游戏类", credit=95),
        _creator("life_a", "生活类", credit=80),
        _creator("life_b", "App类/生活类", credit=85),
    ]
    plan = plan_invites_for_project(
        project_id="p1", project_name="MyGame", region_country="美国",
        ai_category="游戏", quota_remaining=2,
        creator_pool=pool, already_invited_ids=set(), cfg_invite=CFG_INVITE,
    )
    # All 游戏-tagged creators show up in preferred (ranked by credit desc)
    assert [c.handle for c in plan.preferred] == ["gamer_a", "gamer_b"]
    # Fallback fills with all remaining (non-preferred) eligibles, ranked
    assert [c.handle for c in plan.fallback] == ["life_b", "life_a"]
    assert plan.skipped_reason == ""


def test_plan_fallback_fills_gap():
    pool = [
        _creator("gamer_a", "游戏类", credit=99),  # only 1 preferred match
        _creator("life_a", "生活类", credit=80),
        _creator("life_b", "App类/生活类", credit=85),
        _creator("misc", "唱歌类", credit=70),
    ]
    plan = plan_invites_for_project(
        project_id="p1", project_name="MyGame", region_country="美国",
        ai_category="游戏", quota_remaining=3,
        creator_pool=pool, already_invited_ids=set(), cfg_invite=CFG_INVITE,
    )
    assert [c.handle for c in plan.preferred] == ["gamer_a"]
    # Fallback returns ALL leftover (life_b > life_a > misc by credit desc),
    # not just (quota-len(preferred)) of them.
    assert [c.handle for c in plan.fallback] == ["life_b", "life_a", "misc"]
    assert len(plan.all_picks) == 4


def test_plan_no_preferred_uses_all_fallback():
    # AI category "带货" has no preferred tags configured → straight to fallback
    pool = [
        _creator("a", "游戏类", credit=99),
        _creator("b", "生活类", credit=80),
    ]
    plan = plan_invites_for_project(
        project_id="p1", project_name="Shopping promo", region_country="美国",
        ai_category="带货", quota_remaining=2,
        creator_pool=pool, already_invited_ids=set(), cfg_invite=CFG_INVITE,
    )
    assert plan.preferred == []
    assert [c.handle for c in plan.fallback] == ["a", "b"]
    assert plan.skipped_reason == ""


def test_plan_already_invited_excluded():
    pool = [
        _creator("gamer_a", "游戏类", credit=99, user_id="100"),
        _creator("gamer_b", "游戏类", credit=95, user_id="200"),
        _creator("gamer_c", "游戏类", credit=80, user_id="300"),
    ]
    plan = plan_invites_for_project(
        project_id="p1", project_name="MyGame", region_country="美国",
        ai_category="游戏", quota_remaining=3,
        creator_pool=pool, already_invited_ids={"100", "200"}, cfg_invite=CFG_INVITE,
    )
    # Only gamer_c is eligible
    assert [c.handle for c in plan.preferred] == ["gamer_c"]
    assert plan.fallback == []


def test_plan_zero_quota_skips():
    pool = [_creator("a", "游戏类")]
    plan = plan_invites_for_project(
        project_id="p1", project_name="P", region_country="美国",
        ai_category="游戏", quota_remaining=0,
        creator_pool=pool, already_invited_ids=set(), cfg_invite=CFG_INVITE,
    )
    assert plan.preferred == []
    assert plan.fallback == []
    assert "quota_remaining" in plan.skipped_reason


def test_plan_empty_pool_skips():
    plan = plan_invites_for_project(
        project_id="p1", project_name="P", region_country="美国",
        ai_category="游戏", quota_remaining=5,
        creator_pool=[], already_invited_ids=set(), cfg_invite=CFG_INVITE,
    )
    assert "no creators in region" in plan.skipped_reason


def test_plan_skips_when_no_preferred_and_fallback_off():
    pool = [_creator("a", "游戏类")]
    cfg = {"ai_to_preferred_tags": {}, "fallback_to_any": False}
    plan = plan_invites_for_project(
        project_id="p1", project_name="P", region_country="美国",
        ai_category="带货", quota_remaining=5,
        creator_pool=pool, already_invited_ids=set(), cfg_invite=cfg,
    )
    assert plan.preferred == []
    assert plan.fallback == []
    assert plan.skipped_reason != ""


def test_plan_users_without_user_id_are_excluded():
    pool = [
        PoolCreator(handle="ghost", user_id="", region_country="美国",
                    tags=normalize_category_tags("游戏类"), credit_score=99),
        _creator("real", "游戏类", credit=80),
    ]
    plan = plan_invites_for_project(
        project_id="p1", project_name="P", region_country="美国",
        ai_category="游戏", quota_remaining=5,
        creator_pool=pool, already_invited_ids=set(), cfg_invite=CFG_INVITE,
    )
    # Without user_id we can't dedup, so we exclude rather than risk double-invite
    assert [c.handle for c in plan.preferred] == ["real"]


# ---------- load_creator_pool ----------

def test_load_creator_pool_reads_only_listed_sheets(tmp_path):
    xlsx = tmp_path / "creators.xlsx"
    wb = openpyxl.Workbook()
    # Default sheet → rename to a non-creator sheet (should be skipped)
    ws_ignore = wb.active
    ws_ignore.title = "XLD"
    ws_ignore.append(["项目名称", "项目ID"])
    ws_ignore.append(["should not be loaded", "1"])
    # Creator sheet for US
    ws_us = wb.create_sheet("美区项目达人")
    ws_us.append(["达人名称", "达人国家", "User_id", "-", "信用分", "粉丝数",
                  "达人垂类", "粉丝画像"])
    ws_us.append(["alpha", "US", "111", "-", 95, "10K", "游戏类", "Male 80%"])
    ws_us.append(["beta", "US", "222", "-", 88, "5K", "App类/生活类", "Female 60%"])
    # Empty row (handle blank) — should be skipped
    ws_us.append([None, None, None, None, None, None, None])
    wb.save(xlsx)

    pool = load_creator_pool(xlsx, {"美区项目达人": "美国"})
    assert list(pool.keys()) == ["美国"]
    assert len(pool["美国"]) == 2
    alpha, beta = pool["美国"]
    assert alpha.handle == "alpha"
    assert alpha.user_id == "111"
    assert alpha.tags == {"游戏"}
    assert alpha.credit_score == 95
    assert alpha.followers_raw == "10K"
    assert beta.tags == {"app", "生活"}


def test_load_creator_pool_warns_on_missing_sheet(tmp_path):
    xlsx = tmp_path / "creators.xlsx"
    wb = openpyxl.Workbook()
    wb.active.title = "美区项目达人"
    wb["美区项目达人"].append(["达人名称"])
    wb.save(xlsx)

    msgs: list[str] = []
    pool = load_creator_pool(
        xlsx,
        {"美区项目达人": "美国", "日本项目达人": "日本"},
        on_progress=msgs.append,
    )
    assert "美国" in pool
    assert "日本" not in pool
    assert any("no sheet named" in m and "日本" in m for m in msgs)


def test_load_creator_pool_handles_float_user_id(tmp_path):
    """
    When user_id is stored as a plain number (not text-formatted), openpyxl
    returns a float. Loader must coerce to int-string. Production creators.xlsx
    stores IDs as text (avoiding float64 precision loss on 19-digit IDs); this
    test covers the lossy-but-still-functional path with a small int.
    """
    xlsx = tmp_path / "creators.xlsx"
    wb = openpyxl.Workbook()
    wb.active.title = "美区项目达人"
    ws = wb["美区项目达人"]
    ws.append(["达人名称", "达人国家", "User_id", "-", "信用分", "粉丝数", "达人垂类"])
    ws.append(["floaty", "US", 1234567890, "-", 95, "10K", "游戏类"])
    wb.save(xlsx)

    pool = load_creator_pool(xlsx, {"美区项目达人": "美国"})
    creator = pool["美国"][0]
    # int → float → int-string round-trip preserves small-enough numbers
    assert creator.user_id == "1234567890"


def test_invite_plan_original_quota_property():
    """original_quota = quota_remaining + already_invited_count."""
    from tiktok_auto.match import InvitePlan
    plan = InvitePlan(
        project_id="p", project_name="P", region_country="美国", ai_category="游戏",
        quota_remaining=3, already_invited_count=7,
    )
    assert plan.original_quota == 10

    plan2 = InvitePlan(
        project_id="p", project_name="P", region_country="美国", ai_category="游戏",
        quota_remaining=5,  # default already_invited_count=0
    )
    assert plan2.original_quota == 5


def test_build_today_plans_sets_already_invited_count(tmp_path):
    """build_today_plans must populate already_invited_count so 项目名额 is right."""
    from datetime import date, datetime

    from tiktok_auto import history
    from tiktok_auto.match import build_today_plans
    from tiktok_auto.models import Assignment

    db = tmp_path / "h.sqlite"
    history.init_db(db)
    history.record_assignment(db, Assignment(
        project_name="P1", project_id="100", creator_id="c1",
        accepted_at=datetime.now(), status="invited",
    ))
    history.record_assignment(db, Assignment(
        project_name="P1", project_id="100", creator_id="c2",
        accepted_at=datetime.now(), status="invited",
    ))

    pool = {"美国": [_creator("alpha", "游戏类")]}
    today = date.today()
    rows = [{
        "接受时间": f"{today.isoformat()}T10:00:00",
        "项目名": "P1", "项目ID": "100", "国家": "美国",
        "AI 类型": "游戏", "名额": 5,
    }]
    plans = build_today_plans(rows, pool, db, CFG_INVITE)
    assert len(plans) == 1
    assert plans[0].already_invited_count == 2
    assert plans[0].quota_remaining == 3   # 5 - 2
    assert plans[0].original_quota == 5     # reconstructed


def test_load_creator_pool_preserves_string_user_id(tmp_path):
    """Production case: user_id is text-formatted in xlsx, preserving full precision."""
    xlsx = tmp_path / "creators.xlsx"
    wb = openpyxl.Workbook()
    wb.active.title = "美区项目达人"
    ws = wb["美区项目达人"]
    ws.append(["达人名称", "达人国家", "User_id", "-", "信用分", "粉丝数", "达人垂类"])
    ws.append(["realuser", "US", "7478940712308311082", "-", 95, "10K", "游戏类"])
    wb.save(xlsx)

    pool = load_creator_pool(xlsx, {"美区项目达人": "美国"})
    creator = pool["美国"][0]
    assert creator.user_id == "7478940712308311082"


# ---------- write_creators_template_workbook ----------

def test_write_creators_template_workbook_is_loadable(tmp_path):
    """Template must produce a workbook that load_creator_pool can read end-to-end."""
    from tiktok_auto.io_excel import write_creators_template_workbook
    out = tmp_path / "creators.xlsx"
    write_creators_template_workbook(out)
    assert out.exists()

    sheet_map = {
        "美区项目达人": "美国",
        "法区项目达人": "法国",
        "英国项目达人": "英国",
    }
    pool = load_creator_pool(out, sheet_map)
    # 美区 has one example row; others are headers only.
    assert "美国" in pool
    assert len(pool["美国"]) == 1
    assert pool["美国"][0].handle == "example_handle"
    assert pool["美国"][0].tags == {"游戏"}
    assert pool["法国"] == []
    assert pool["英国"] == []
