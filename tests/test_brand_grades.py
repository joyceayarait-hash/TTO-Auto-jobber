"""Unit tests for brand_grades loader. Use openpyxl to fabricate fixtures."""
from __future__ import annotations

import openpyxl
import pytest

from tiktok_auto.brand_grades import (
    BrandGrade,
    load_brand_grades,
    lookup_grade,
    normalize_brand,
)

# ---------- normalize_brand -------------------------------------------------

def test_normalize_brand_lowercases_and_collapses_whitespace():
    assert normalize_brand("  The Cozy  Florist ") == "the cozy florist"
    assert normalize_brand("YarnPal") == "yarnpal"
    assert normalize_brand("") == ""
    assert normalize_brand(None) == ""


# ---------- load_brand_grades: file missing → empty + warning ---------------

def test_missing_file_returns_empty_with_warning(tmp_path):
    msgs: list[str] = []
    out = load_brand_grades(tmp_path / "nonexistent.xlsx", on_progress=msgs.append)
    assert out == {}
    assert any("not found" in m.lower() for m in msgs)


# ---------- load_brand_grades: happy path with full schema ------------------

def _make_xlsx(tmp_path, headers: list, rows: list[list], sheet_name="品牌评分排名"):
    p = tmp_path / "brand-grades.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append(headers)
    for r in rows:
        ws.append(r)
    wb.save(p)
    return p


def test_loads_brand_grade_score_rank_rates(tmp_path):
    p = _make_xlsx(
        tmp_path,
        headers=["排名", "品牌", "评分", "等级", "成功率%", "投流率%"],
        rows=[
            [1,   "The Cozy Florist", 91,    "A", 79.8, 98.7],
            [2,   "Dark War Survival", 78.8, "A", 53.7, 89.1],
            [50,  "SomeApp",           55,   "B", 50.0, 80.0],
            [200, "MediumBrand",       35,   "C", 30.0, 60.0],
            [340, "WeakBrand",         25,   "D", 10.0, 40.0],
        ],
    )
    out = load_brand_grades(p)
    assert len(out) == 5
    cozy = out["the cozy florist"]
    assert isinstance(cozy, BrandGrade)
    assert cozy.grade == "A"
    assert cozy.score == 91.0
    assert cozy.rank == 1
    assert cozy.success_rate == 79.8
    assert cozy.delivery_rate == 98.7
    assert out["dark war survival"].grade == "A"
    assert out["weakbrand"].grade == "D"
    assert out["weakbrand"].success_rate == 10.0


def test_rates_optional_when_columns_absent(tmp_path):
    """Loader must still work when success/delivery columns are missing."""
    p = _make_xlsx(
        tmp_path,
        headers=["品牌", "等级"],
        rows=[["MinimalBrand", "A"]],
    )
    out = load_brand_grades(p)
    bg = out["minimalbrand"]
    assert bg.grade == "A"
    assert bg.success_rate is None
    assert bg.delivery_rate is None
    assert bg.score is None


# ---------- case-insensitive lookup -----------------------------------------

def test_lookup_is_case_insensitive_and_whitespace_tolerant(tmp_path):
    p = _make_xlsx(
        tmp_path,
        headers=["品牌", "等级"],
        rows=[["The Cozy Florist", "A"]],
    )
    grades = load_brand_grades(p)
    assert lookup_grade("THE COZY FLORIST", grades).grade == "A"
    assert lookup_grade("  the  cozy  florist  ", grades).grade == "A"
    assert lookup_grade("Unknown", grades) is None


# ---------- header column auto-detect ---------------------------------------

def test_auto_detects_english_headers(tmp_path):
    p = _make_xlsx(
        tmp_path,
        headers=["Brand", "Grade", "Score"],
        rows=[["YarnPal", "A", 79.3]],
    )
    grades = load_brand_grades(p)
    assert grades["yarnpal"].grade == "A"
    assert grades["yarnpal"].score == 79.3


def test_auto_detects_when_columns_are_reordered(tmp_path):
    p = _make_xlsx(
        tmp_path,
        headers=["X", "等级", "Y", "品牌", "Z"],
        rows=[[None, "B", None, "OddOrder", None]],
    )
    grades = load_brand_grades(p)
    assert grades["oddorder"].grade == "B"


# ---------- robustness ------------------------------------------------------

def test_skips_blank_rows_and_partial_rows(tmp_path):
    p = _make_xlsx(
        tmp_path,
        headers=["品牌", "等级"],
        rows=[
            ["RealBrand", "A"],
            [None, None],          # fully blank
            ["NoGrade", None],     # missing grade
            [None, "B"],           # missing brand
            ["", "C"],             # empty brand
            ["SpaceyBrand   ", "  D  "],  # trimmed
        ],
    )
    grades = load_brand_grades(p)
    assert set(grades.keys()) == {"realbrand", "spaceybrand"}
    assert grades["spaceybrand"].grade == "D"


def test_raises_when_required_columns_missing(tmp_path):
    p = _make_xlsx(
        tmp_path,
        headers=["排名", "评分"],
        rows=[[1, 91]],
    )
    with pytest.raises(ValueError, match="could not find required columns"):
        load_brand_grades(p)


def test_header_not_on_first_row(tmp_path):
    """Real-world export: row 1 is a merged title (e.g. only '排名'), real
    headers on row 2. Loader must scan down to find the header row."""
    p = tmp_path / "brand-grades.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "品牌评分排名"
    ws.append(["排名"])                                  # title-ish junk row
    ws.append(["排名", "品牌", "评分", "等级", "成功率%", "投流率%"])  # real header
    ws.append([1, "TitleRowBrand", 88, "A", 70.5, 92.0])
    wb.save(p)

    msgs: list[str] = []
    grades = load_brand_grades(p, on_progress=msgs.append)
    bg = grades["titlerowbrand"]
    assert bg.grade == "A"
    assert bg.success_rate == 70.5
    assert any("header found on row 2" in m for m in msgs)


def test_falls_back_to_first_sheet_when_preferred_absent(tmp_path):
    p = _make_xlsx(
        tmp_path,
        headers=["品牌", "等级"],
        rows=[["OnlySheetBrand", "A"]],
        sheet_name="MySheet",
    )
    msgs: list[str] = []
    grades = load_brand_grades(p, on_progress=msgs.append)
    assert grades["onlysheetbrand"].grade == "A"
    assert any("falling back" in m.lower() for m in msgs)
