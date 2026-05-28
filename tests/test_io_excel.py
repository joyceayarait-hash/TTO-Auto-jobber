from __future__ import annotations

from datetime import datetime

import pandas as pd

from tiktok_auto import history, io_excel
from tiktok_auto.models import Assignment


def _make_order(**overrides) -> dict:
    base = {
        "project_name": "Test Project",
        "brand": "TestBrand",
        "required_creators": "5",
        "time_remaining": "12h",
        "ai_category": "game",
        "ai_reason": "mobile RPG",
        "ai_confidence": 0.9,
        "description_zh": "中文译文",
        "_labels": {
            "项目名称": "Test Project",
            "品牌名称": "TestBrand",
            "项目描述": "Original description text.",
            "项目国家/地区": "美国",
            "项目语言": "英语",
            "达人类别": "游戏",
            "项目名额": "5",
        },
    }
    base.update(overrides)
    return base


def test_write_review_sheet_creates_file_with_expected_columns(tmp_path):
    out = tmp_path / "review.xlsx"
    io_excel.write_review_sheet([_make_order()], history_db=None, out_path=out)
    assert out.exists()
    df = pd.read_excel(out, engine="openpyxl")
    assert list(df.columns) == io_excel.REVIEW_COLUMNS


def test_write_review_sheet_populates_fields(tmp_path):
    out = tmp_path / "review.xlsx"
    io_excel.write_review_sheet(
        [_make_order(project_name="P1", brand="B1")],
        history_db=None,
        out_path=out,
    )
    df = pd.read_excel(out, engine="openpyxl")
    row = df.iloc[0]
    assert row["项目名"] == "P1"
    assert row["品牌"] == "B1"
    assert row["AI 类型"] == "game"
    assert row["AI 理由"] == "mobile RPG"
    assert row["AI 置信度"] == 0.9
    assert row["国家"] == "美国"
    assert row["描述(中文)"] == "中文译文"
    assert row["描述(原文)"] == "Original description text."
    assert row["TikTok 达人类别"] == "游戏"


def test_write_review_sheet_accept_and_notes_blank(tmp_path):
    out = tmp_path / "review.xlsx"
    io_excel.write_review_sheet([_make_order()], history_db=None, out_path=out)
    df = pd.read_excel(out, engine="openpyxl")
    row = df.iloc[0]
    assert pd.isna(row["accept"]) or row["accept"] == ""
    assert pd.isna(row["notes"]) or row["notes"] == ""


def test_write_review_sheet_uses_history_for_same_name_count(tmp_path):
    db = tmp_path / "h.sqlite"
    history.init_db(db)
    for _ in range(3):
        history.record_assignment(
            db,
            Assignment(
                project_name="Hot Project",
                accepted_at=datetime.now(),
                status="accepted",
            ),
        )
    out = tmp_path / "review.xlsx"
    io_excel.write_review_sheet(
        [_make_order(project_name="Hot Project"), _make_order(project_name="Cold Project")],
        history_db=db,
        out_path=out,
    )
    df = pd.read_excel(out, engine="openpyxl")
    assert df.iloc[0]["7日同名次数"] == 3
    assert df.iloc[1]["7日同名次数"] == 0


def test_write_review_sheet_handles_missing_labels(tmp_path):
    # No _labels — should not crash, just empty fields
    order = {"project_name": "Plain", "brand": "X"}
    out = tmp_path / "review.xlsx"
    io_excel.write_review_sheet([order], history_db=None, out_path=out)
    df = pd.read_excel(out, engine="openpyxl")
    assert df.iloc[0]["项目名"] == "Plain"
    assert df.iloc[0]["品牌"] == "X"
