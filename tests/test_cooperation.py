from __future__ import annotations

import pytest

from tiktok_auto.scrape.cooperation import (
    _PROJECT_ID_RE,
    _has_remaining_with_no_invites,
    _parse_region,
    filter_fresh_accept_candidates,
    match_exact,
    match_with_ai,
)

# ---------- _PROJECT_ID_RE ----------

@pytest.mark.parametrize("text,expected", [
    # Glued to letters (Playwright text_content() drops separators)
    ("Heiress7579191084698451981", "7579191084698451981"),
    ("Block Crush!7579191084698451981", "7579191084698451981"),
    # Separated by pipe or whitespace
    ("Heiress | 7579191084698451981", "7579191084698451981"),
    ("Heiress 7579191084698451981", "7579191084698451981"),
    # No ID
    ("just text no number", None),
    # 10 digits too short, 25 digits too long — should NOT match
    ("phone 1234567890", None),
    ("blob 12345678901234567890123456", None),
    # Exactly 12 digits — min boundary
    ("foo 123456789012 bar", "123456789012"),
    # Embedded in a longer numeric blob (not isolated) — must NOT match
    ("999999999999999999999", None),  # 21 digits = too long, no inner match
])
def test_project_id_regex(text, expected):
    m = _PROJECT_ID_RE.search(text)
    assert (m.group(0) if m else None) == expected


# ---------- _has_remaining_with_no_invites ----------

@pytest.mark.parametrize("cells,expected", [
    (["foo", "5", "0", "bar"], True),       # 5 → 0 adjacent
    (["foo", "5", "", "bar"], True),        # 5 → empty adjacent
    (["foo", "5", "--", "bar"], True),      # 5 → "--" adjacent (placeholder)
    (["foo", "5", "3", "bar"], False),      # 5 → 3 (creators invited)
    (["foo", "0", "0", "bar"], False),      # 0 → 0 (no remaining)
    (["abc", "def"], False),                # no integers
    ([], False),
])
def test_has_remaining_with_no_invites(cells, expected):
    assert _has_remaining_with_no_invites(cells) == expected


# ---------- filter_fresh_accept_candidates ----------

def _row(name="P", pid="100", cells=None):
    return {
        "project_name": name,
        "project_id": pid,
        "region": "us_ttp",
        "cells": cells or [],
        "page_index": 1,
    }


def test_filter_keeps_only_fresh_accept_rows():
    rows = [
        _row("FreshA", "1", ["FreshA 1", "BrandA", "美国", "5", "0",
                              "大规模达人内容", "邀请达人 0/5", "20h"]),
        _row("InProgress", "2", ["InProgress 2", "BrandB", "美国", "5", "3",
                                  "大规模达人内容", "邀请达人 3/5", "10h"]),
        _row("Wrong-Type", "3", ["Wrong 3", "BrandC", "美国", "5", "0",
                                  "一对一专属内容", "邀请达人 0/5", "20h"]),
        _row("Done", "4", ["Done 4", "BrandD", "美国", "5", "0",
                            "大规模达人内容", "已完成", "0h"]),
        _row("FreshB", "5", ["FreshB 5", "BrandE", "美国", "3", "--",
                              "大规模达人内容", "邀请达人 0/3", "18h"]),
    ]
    out = filter_fresh_accept_candidates(rows)
    assert [r["project_name"] for r in out] == ["FreshA", "FreshB"]


def test_filter_returns_empty_when_nothing_matches():
    rows = [_row("X", "1", ["X 1", "Brand", "美国", "5", "3",
                             "大规模达人内容", "邀请达人 3/5"])]
    assert filter_fresh_accept_candidates(rows) == []


# ---------- match_exact ----------

def test_match_exact_one_to_one():
    coop = [_row("A"), _row("B"), _row("C")]
    out = match_exact(["A", "B", "C"], coop)
    assert out == {0: 0, 1: 1, 2: 2}


def test_match_exact_uses_each_coop_only_once():
    """Two accepts with same name → first one wins the unique coop row."""
    coop = [_row("Dup")]
    out = match_exact(["Dup", "Dup"], coop)
    assert out == {0: 0, 1: None}


def test_match_exact_unknown_returns_none():
    coop = [_row("A")]
    out = match_exact(["Missing"], coop)
    assert out == {0: None}


def test_match_exact_handles_whitespace():
    coop = [_row("  PaddedName  ")]
    out = match_exact(["PaddedName"], coop)
    assert out == {0: 0}


# ---------- match_with_ai ----------

class _FakeLLMResponse:
    def __init__(self, text):
        self.text = text
        self.input_tokens = 50
        self.output_tokens = 20
        self.model = "fake"
        self.provider = "fake"


class _FakeProvider:
    def __init__(self, reply):
        self.reply = reply
        self.last_user = None

    def complete(self, system, user, max_tokens=256):
        self.last_user = user
        return _FakeLLMResponse(self.reply)


def test_match_with_ai_pairs_by_letter():
    """LLM returns {'1': 'B', '2': 'A'} → maps to indices 1, 0."""
    accepted = [{"name": "A1"}, {"name": "A2"}]
    coop = [_row("CoopA"), _row("CoopB")]
    provider = _FakeProvider('{"1": "B", "2": "A"}')
    msgs = []
    out = match_with_ai(accepted, coop, provider, msgs.append)
    assert out == {0: 1, 1: 0}


def test_match_with_ai_strips_markdown_fence():
    provider = _FakeProvider('```json\n{"1": "A"}\n```')
    out = match_with_ai(
        [{"name": "A"}], [_row("CoopA")], provider, lambda _m: None,
    )
    assert out == {0: 0}


def test_match_with_ai_none_returns_none_pair():
    provider = _FakeProvider('{"1": "none"}')
    out = match_with_ai(
        [{"name": "A"}], [_row("CoopA")], provider, lambda _m: None,
    )
    assert out == {0: None}


def test_match_with_ai_invalid_json_returns_all_none():
    provider = _FakeProvider("not json at all")
    out = match_with_ai(
        [{"name": "A"}, {"name": "B"}], [_row("CoopA")], provider, lambda _m: None,
    )
    assert out == {0: None, 1: None}


def test_match_with_ai_out_of_range_letter_returns_none():
    """LLM says 'Z' but only 1 candidate exists → out-of-range, return None."""
    provider = _FakeProvider('{"1": "Z"}')
    out = match_with_ai(
        [{"name": "A"}], [_row("CoopA")], provider, lambda _m: None,
    )
    assert out == {0: None}


def test_match_with_ai_empty_inputs():
    provider = _FakeProvider("never called")
    assert match_with_ai([], [_row("A")], provider, lambda _m: None) == {}
    assert match_with_ai([{"name": "X"}], [], provider, lambda _m: None) == {0: None}


def test_match_with_ai_includes_metadata_in_prompt():
    """Brand / ai_category / region must reach the LLM prompt."""
    provider = _FakeProvider('{"1": "A"}')
    match_with_ai(
        [{"name": "Block Crush!", "brand": "GameCo", "ai_category": "游戏",
          "region": "us_ttp"}],
        [_row("Block Crush!", "100", ["Block 100", "GameCo", "美国"])],
        provider, lambda _m: None,
    )
    user_prompt = provider.last_user
    assert "Block Crush!" in user_prompt
    assert "GameCo" in user_prompt
    assert "游戏" in user_prompt
    assert "us_ttp" in user_prompt


# ---------- _parse_region ----------

def test_parse_region_from_url():
    assert _parse_region("https://x.com/?region=us_ttp") == "us_ttp"
    assert _parse_region("https://x.com/?other=y&region=eu_ttp&z=w") == "eu_ttp"
    assert _parse_region("") == ""
    assert _parse_region("https://x.com/no-region") == ""
