from __future__ import annotations

from datetime import datetime

import pandas as pd

from tiktok_auto import io_excel
from tiktok_auto.models import AcceptResult, ReviewedOrder


def _write_minimal_review_xlsx(path, rows):
    df = pd.DataFrame(rows, columns=io_excel.REVIEW_COLUMNS)
    df.to_excel(path, index=False, engine="openpyxl")


def test_read_review_sheet_basic(tmp_path):
    out = tmp_path / "r.xlsx"
    _write_minimal_review_xlsx(out, [
        {"项目名": "A", "品牌": "BrandA", "accept": "Y"},
        {"项目名": "B", "品牌": "BrandB", "accept": "N"},
        {"项目名": "C", "品牌": "BrandC", "accept": ""},
        {"项目名": "D", "品牌": "BrandD", "accept": "是"},
        {"项目名": "E", "品牌": "BrandE", "accept": "否"},
    ])
    reviewed = io_excel.read_review_sheet(out)
    assert [r.project_name for r in reviewed] == ["A", "B", "C", "D", "E"]
    assert [r.decision for r in reviewed] == ["accept", "reject", "skip", "accept", "reject"]
    # accept @property kept for backward compat / convenience
    assert [r.accept for r in reviewed] == [True, False, False, True, False]


def test_read_review_sheet_skips_empty_project_name(tmp_path):
    out = tmp_path / "r.xlsx"
    _write_minimal_review_xlsx(out, [
        {"项目名": "A", "品牌": "X", "accept": "Y"},
        {"项目名": "", "品牌": "X", "accept": "Y"},
    ])
    reviewed = io_excel.read_review_sheet(out)
    assert len(reviewed) == 1
    assert reviewed[0].project_name == "A"


def test_read_review_sheet_missing_required_column_raises(tmp_path):
    out = tmp_path / "bad.xlsx"
    pd.DataFrame([{"foo": 1}]).to_excel(out, index=False, engine="openpyxl")
    try:
        io_excel.read_review_sheet(out)
    except ValueError as e:
        assert "missing required columns" in str(e)
        return
    raise AssertionError("expected ValueError")


def test_append_to_collection_creates_then_appends(tmp_path):
    out = tmp_path / "2026-05-accepted.xlsx"
    r1 = AcceptResult(
        reviewed=ReviewedOrder(project_name="P1", brand="B1", decision="accept"),
        status="matched",
        accepted_at=datetime(2026, 5, 28, 10, 0, 0),
        project_id="1111",
        labels={"项目国家/地区": "美国"},
    )
    io_excel.append_to_collection([r1], out)
    df = pd.read_excel(out, engine="openpyxl")
    assert len(df) == 1
    assert df.iloc[0]["项目名"] == "P1"
    assert df.iloc[0]["项目ID"] == 1111 or str(df.iloc[0]["项目ID"]) == "1111"
    assert df.iloc[0]["国家"] == "美国"

    r2 = AcceptResult(
        reviewed=ReviewedOrder(project_name="P2", brand="B2", decision="accept"),
        status="matched",
        accepted_at=datetime(2026, 5, 28, 11, 0, 0),
        project_id="2222",
    )
    io_excel.append_to_collection([r2], out)
    df2 = pd.read_excel(out, engine="openpyxl")
    assert len(df2) == 2
    assert df2.iloc[1]["项目名"] == "P2"


def test_append_to_collection_columns_match_template(tmp_path):
    out = tmp_path / "x.xlsx"
    r = AcceptResult(
        reviewed=ReviewedOrder(project_name="P", brand="B", decision="accept"),
        status="accepted",
        accepted_at=datetime.now(),
    )
    io_excel.append_to_collection([r], out)
    df = pd.read_excel(out, engine="openpyxl")
    assert list(df.columns) == io_excel.COLLECTION_COLUMNS


def test_append_to_collection_dedupes_by_project_id(tmp_path):
    """Re-running process or recover with the same project shouldn't pile up duplicates."""
    out = tmp_path / "x.xlsx"
    base = AcceptResult(
        reviewed=ReviewedOrder(project_name="P1", brand="B1", decision="accept"),
        status="matched",
        accepted_at=datetime(2026, 5, 28, 10, 0, 0),
        project_id="7000000000000000001",
        labels={"项目国家/地区": "美国"},
    )
    io_excel.append_to_collection([base], out)
    # Write the SAME project again with different labels (e.g. fuller second pass)
    second = AcceptResult(
        reviewed=ReviewedOrder(project_name="P1", brand="B1", decision="accept"),
        status="matched",
        accepted_at=datetime(2026, 5, 28, 11, 0, 0),
        project_id="7000000000000000001",
        labels={"项目国家/地区": "美国", "联系人电子邮件": "fuller@x.com"},
    )
    io_excel.append_to_collection([second], out)

    df = pd.read_excel(out, engine="openpyxl", dtype={"项目ID": str})
    # Only ONE row for project_id 7000000000000000001 — the newer one
    p1_rows = df[df["项目ID"] == "7000000000000000001"]
    assert len(p1_rows) == 1
    assert p1_rows.iloc[0]["联系人电子邮件"] == "fuller@x.com"


def test_append_to_collection_preserves_rows_without_project_id(tmp_path):
    """Rows with empty project_id (e.g. unmatched-but-stored) should not collide."""
    out = tmp_path / "x.xlsx"
    r1 = AcceptResult(
        reviewed=ReviewedOrder(project_name="No-ID-A", brand="X", decision="accept"),
        status="unmatched",
        accepted_at=datetime.now(),
        project_id="",
    )
    r2 = AcceptResult(
        reviewed=ReviewedOrder(project_name="No-ID-B", brand="Y", decision="accept"),
        status="unmatched",
        accepted_at=datetime.now(),
        project_id="",
    )
    io_excel.append_to_collection([r1, r2], out)
    df = pd.read_excel(out, engine="openpyxl")
    # Both kept (dedup must not collapse empty-ID rows together)
    assert len(df) == 2
