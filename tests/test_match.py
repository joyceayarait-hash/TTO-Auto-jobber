from __future__ import annotations

from tiktok_auto.scrape.accept import _parse_region, match_cooperation_rows


def test_parse_region_from_typical_tiktok_one_url():
    url = "https://ads.tiktok.com/creative/forpartners/management/campaigns/7624126815286902798?region=us_ttp&filter=%7B%7D"
    assert _parse_region(url) == "us_ttp"


def test_parse_region_handles_other_locales():
    assert _parse_region("/foo?region=jp_ttp&x=1") == "jp_ttp"
    assert _parse_region("/foo?x=1&region=id_ttp") == "id_ttp"


def test_parse_region_returns_empty_when_absent():
    assert _parse_region("https://example.com/foo") == ""
    assert _parse_region("") == ""


def _coop(name: str, pid: str = "0"):
    return {"project_name": name, "project_id": pid, "update_time": ""}


def test_match_in_order_one_to_one():
    accepted = ["A", "B", "C"]
    coop = [_coop("A"), _coop("B"), _coop("C")]
    pairs = match_cooperation_rows(accepted, coop)
    assert pairs == [(0, 0), (1, 1), (2, 2)]


def test_match_with_extra_cooperation_rows():
    # cooperation has older rows that aren't ours; ours are at top
    accepted = ["A", "B"]
    coop = [_coop("A"), _coop("B"), _coop("OldX"), _coop("OldY")]
    pairs = match_cooperation_rows(accepted, coop)
    assert pairs == [(0, 0), (1, 1)]


def test_match_unmatched_when_missing():
    accepted = ["A", "Missing"]
    coop = [_coop("A"), _coop("Other")]
    pairs = match_cooperation_rows(accepted, coop)
    assert pairs == [(0, 0), (1, None)]


def test_match_duplicate_names_consumes_in_order():
    accepted = ["Dup", "Dup"]
    coop = [_coop("Dup", pid="111"), _coop("Dup", pid="222")]
    pairs = match_cooperation_rows(accepted, coop)
    # First accepted Dup gets first coop row; second accepted Dup gets second
    assert pairs == [(0, 0), (1, 1)]


def test_match_skips_already_used():
    accepted = ["A", "A"]
    coop = [_coop("A"), _coop("B"), _coop("A")]
    pairs = match_cooperation_rows(accepted, coop)
    assert pairs == [(0, 0), (1, 2)]


def test_match_whitespace_insensitive():
    accepted = [" A "]
    coop = [_coop("A")]
    pairs = match_cooperation_rows(accepted, coop)
    assert pairs == [(0, 0)]
