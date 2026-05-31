from __future__ import annotations

from pathlib import Path

import openpyxl
import pandas as pd
import pytest

from tiktok_auto import io_excel

fill_tracking_sheet = io_excel.fill_tracking_sheet
FillError = io_excel.FillError


CFG_BASE = {
    "tracking": {
        "primary_key": "项目ID",
        "header_row": 1,
        "backup_dir": "data/tracking-backups",
        "url_format": "https://ads.tiktok.com/c/{project_id}?region={region}",
        "default_region": "us_ttp",
        "column_map": {
            "项目名称": "项目名",
            "项目ID": "项目ID",
            "邀请日期": "@date_only:接受时间",
            "国家": "国家",
            "品牌名称": "品牌",
            "项目网址": "@project_url",
        },
    }
}


def _write_collection(path: Path, rows: list[dict]) -> None:
    df = pd.DataFrame(rows, columns=io_excel.COLLECTION_COLUMNS)
    df.to_excel(path, index=False, engine="openpyxl")


def _make_tracking_xlsx(
    path: Path,
    headers: list[str],
    rows: list[dict],
    *,
    add_formula_in_col: str | None = None,
) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    for i, h in enumerate(headers, start=1):
        ws.cell(row=1, column=i, value=h)
    for r_idx, row_dict in enumerate(rows, start=2):
        for c_idx, h in enumerate(headers, start=1):
            ws.cell(row=r_idx, column=c_idx, value=row_dict.get(h))
        if add_formula_in_col:
            col_idx = headers.index(add_formula_in_col) + 1
            ws.cell(row=r_idx, column=col_idx, value="=ROW()")
    wb.save(path)


def _row_dict(**kw):
    base = {
        "接受时间": "",
        "项目名": "",
        "项目ID": "",
        "region": "",
        "品牌": "",
        "AI 类型": "",
        "国家": "",
        "语言": "",
        "名额": "",
        "联系人电子邮件": "",
        "联系人姓名": "",
        "电话号码": "",
        "项目描述(原文)": "",
        "项目描述(中文)": "",
        "达人类别": "",
        "偏好的达人说明": "",
        "解决方案类型": "",
        "粉丝性别": "",
        "粉丝年龄": "",
        "视频指南": "",
        "广告授权期限": "",
        "状态": "",
        "备注": "",
    }
    base.update(kw)
    return base


def test_fill_dry_run_reports_correctly_does_not_modify(tmp_path):
    coll = tmp_path / "coll.xlsx"
    track = tmp_path / "track.xlsx"
    _write_collection(coll, [
        _row_dict(项目名="P1", 项目ID="111", 品牌="B1", 国家="美国", region="us_ttp",
                  接受时间="2026-05-28T10:30:00"),
        _row_dict(项目名="P2", 项目ID="222", 品牌="B2", 国家="日本", region="jp_ttp",
                  接受时间="2026-05-28T11:00:00"),
    ])
    _make_tracking_xlsx(
        track,
        headers=["操作人", "项目名称", "项目ID", "邀请日期", "国家", "品牌名称", "项目网址"],
        rows=[{"操作人": "kept", "项目名称": "P1_old", "项目ID": "111",
               "邀请日期": "2024-01-01", "国家": "old", "品牌名称": "old"}],
    )
    cfg = CFG_BASE
    report = fill_tracking_sheet(coll, track, cfg, dry_run=True)
    assert report.updated == 1
    assert report.added == 1
    assert report.skipped_no_id == 0
    assert report.backup_path is None

    # Confirm tracking xlsx is unchanged.
    wb = openpyxl.load_workbook(track)
    ws = wb.active
    assert ws.cell(row=2, column=2).value == "P1_old"
    assert ws.cell(row=2, column=5).value == "old"
    # No 3rd row added in dry-run
    assert ws.max_row == 2


def test_fill_update_overwrites_mapped_cells_but_preserves_unmapped(tmp_path, monkeypatch):
    coll = tmp_path / "coll.xlsx"
    track = tmp_path / "track.xlsx"
    _write_collection(coll, [
        _row_dict(项目名="P1", 项目ID="111", 品牌="B1_new", 国家="美国", region="us_ttp",
                  接受时间="2026-05-28T10:30:00"),
    ])
    _make_tracking_xlsx(
        track,
        headers=["操作人", "项目名称", "项目ID", "邀请日期", "国家", "品牌名称", "项目网址",
                 "分配达人", "分配达人操作人"],
        rows=[{"操作人": "alice", "项目名称": "P1_old", "项目ID": "111",
               "邀请日期": "2024-01-01", "国家": "old", "品牌名称": "B1_old",
               "项目网址": "", "分配达人": "creator_handle_kept", "分配达人操作人": "bob"}],
    )
    monkeypatch.setattr(
        "tiktok_auto.io_excel.paths.resolve_from_root",
        lambda p: tmp_path / p,
    )
    report = fill_tracking_sheet(coll, track, CFG_BASE, dry_run=False)
    assert report.updated == 1
    assert report.added == 0
    assert report.backup_path is not None and report.backup_path.exists()

    wb = openpyxl.load_workbook(track)
    ws = wb.active
    headers = [c.value for c in ws[1]]
    row = {h: ws.cell(row=2, column=i + 1).value for i, h in enumerate(headers)}
    # Mapped columns updated
    assert row["项目名称"] == "P1"
    assert row["品牌名称"] == "B1_new"
    assert row["国家"] == "美国"
    assert str(row["邀请日期"])[:10] == "2026-05-28"
    assert row["项目网址"] == "https://ads.tiktok.com/c/111?region=us_ttp"
    # Unmapped columns kept
    assert row["操作人"] == "alice"
    assert row["分配达人"] == "creator_handle_kept"
    assert row["分配达人操作人"] == "bob"


def test_fill_add_appends_new_rows_when_pk_absent(tmp_path, monkeypatch):
    coll = tmp_path / "coll.xlsx"
    track = tmp_path / "track.xlsx"
    _write_collection(coll, [
        _row_dict(项目名="P_new", 项目ID="999", 品牌="Brand_new", 国家="美国",
                  region="us_ttp", 接受时间="2026-05-28T12:00:00"),
    ])
    _make_tracking_xlsx(
        track,
        headers=["操作人", "项目名称", "项目ID", "邀请日期", "国家", "品牌名称", "项目网址"],
        rows=[{"项目名称": "P_existing", "项目ID": "111", "国家": "美国"}],
    )
    monkeypatch.setattr(
        "tiktok_auto.io_excel.paths.resolve_from_root",
        lambda p: tmp_path / p,
    )
    report = fill_tracking_sheet(coll, track, CFG_BASE, dry_run=False)
    assert report.added == 1
    assert report.updated == 0

    wb = openpyxl.load_workbook(track)
    ws = wb.active
    assert ws.max_row == 3
    new_row = {ws.cell(row=1, column=c).value: ws.cell(row=3, column=c).value
               for c in range(1, ws.max_column + 1)}
    assert new_row["项目名称"] == "P_new"
    assert new_row["项目ID"] == "999"
    assert new_row["品牌名称"] == "Brand_new"
    assert new_row["项目网址"] == "https://ads.tiktok.com/c/999?region=us_ttp"


def test_fill_skips_collection_rows_without_project_id(tmp_path):
    coll = tmp_path / "coll.xlsx"
    track = tmp_path / "track.xlsx"
    _write_collection(coll, [
        _row_dict(项目名="P_noid", 项目ID="", 品牌="B"),
        _row_dict(项目名="P_ok", 项目ID="555", 品牌="B"),
    ])
    _make_tracking_xlsx(
        track,
        headers=["项目名称", "项目ID", "邀请日期", "国家", "品牌名称", "项目网址"],
        rows=[],
    )
    report = fill_tracking_sheet(coll, track, CFG_BASE, dry_run=True)
    assert report.skipped_no_id == 1
    assert report.added == 1


def test_fill_raises_when_tracking_missing_required_columns(tmp_path):
    coll = tmp_path / "coll.xlsx"
    track = tmp_path / "track.xlsx"
    _write_collection(coll, [_row_dict(项目名="P", 项目ID="1", 品牌="B")])
    _make_tracking_xlsx(track, headers=["wrong_col"], rows=[])
    with pytest.raises(FillError, match="missing columns"):
        fill_tracking_sheet(coll, track, CFG_BASE, dry_run=True)


def test_fill_warns_on_missing_region_uses_default(tmp_path, monkeypatch):
    coll = tmp_path / "coll.xlsx"
    track = tmp_path / "track.xlsx"
    _write_collection(coll, [
        _row_dict(项目名="P", 项目ID="111", region="",
                  接受时间="2026-05-28T10:00:00"),
    ])
    _make_tracking_xlsx(
        track,
        headers=["项目名称", "项目ID", "邀请日期", "国家", "品牌名称", "项目网址"],
        rows=[],
    )
    monkeypatch.setattr(
        "tiktok_auto.io_excel.paths.resolve_from_root",
        lambda p: tmp_path / p,
    )
    report = fill_tracking_sheet(coll, track, CFG_BASE, dry_run=False)
    assert any("region missing" in w for w in report.warnings)
    wb = openpyxl.load_workbook(track)
    ws = wb.active
    col_idx = [c.value for c in ws[1]].index("项目网址") + 1
    url = ws.cell(row=2, column=col_idx).value
    assert "region=us_ttp" in url


def test_fill_preserves_formulas_in_unmapped_columns(tmp_path, monkeypatch):
    coll = tmp_path / "coll.xlsx"
    track = tmp_path / "track.xlsx"
    _write_collection(coll, [
        _row_dict(项目名="P1", 项目ID="111", 品牌="B1", 国家="美国",
                  region="us_ttp", 接受时间="2026-05-28T10:00:00"),
    ])
    # Build tracking with an extra "进度" column whose row has a formula.
    headers = ["项目名称", "项目ID", "邀请日期", "国家", "品牌名称", "项目网址", "进度"]
    wb = openpyxl.Workbook()
    ws = wb.active
    for i, h in enumerate(headers, start=1):
        ws.cell(row=1, column=i, value=h)
    ws.cell(row=2, column=1, value="P1_old")
    ws.cell(row=2, column=2, value="111")
    ws.cell(row=2, column=7, value="=LEN(A2)")
    wb.save(track)
    monkeypatch.setattr(
        "tiktok_auto.io_excel.paths.resolve_from_root",
        lambda p: tmp_path / p,
    )
    fill_tracking_sheet(coll, track, CFG_BASE, dry_run=False)
    wb2 = openpyxl.load_workbook(track)
    ws2 = wb2.active
    # Formula preserved (openpyxl returns the formula string, not the value)
    assert ws2.cell(row=2, column=7).value == "=LEN(A2)"


def test_normalize_pk_coerces_float_to_int_string():
    assert io_excel._normalize_pk(7624126815286902800.0) == "7624126815286902784"
    # float .is_integer() coercion is intentional; .0 → int string
    assert io_excel._normalize_pk(111.0) == "111"
    assert io_excel._normalize_pk("  abc  ") == "abc"
    assert io_excel._normalize_pk(42) == "42"


# ---------- @project_url resolver: prefer captured 项目网址, fallback to template ----------

def test_fill_uses_captured_project_url_when_present(tmp_path, monkeypatch):
    """If collection has 项目网址 populated (from cooperation navigation),
    fill uses it directly — NOT the url_format template."""
    coll = tmp_path / "coll.xlsx"
    track = tmp_path / "track.xlsx"
    real_url = "https://ads.tiktok.com/creative/forpartners/management/campaigns/9999999?region=us_ttp"
    _write_collection(coll, [
        _row_dict(项目名="P1", 项目ID="111", 品牌="B1", 国家="美国",
                  region="us_ttp", 项目网址=real_url,
                  接受时间="2026-05-30T10:00:00"),
    ])
    _make_tracking_xlsx(
        track,
        headers=["项目名称", "项目ID", "邀请日期", "国家", "品牌名称", "项目网址"],
        rows=[],
    )
    monkeypatch.setattr(
        "tiktok_auto.io_excel.paths.resolve_from_root",
        lambda p: tmp_path / p,
    )
    fill_tracking_sheet(coll, track, CFG_BASE, dry_run=False)
    wb = openpyxl.load_workbook(track)
    ws = wb.active
    # Row 2 = first data row; column 6 = 项目网址 in our test layout
    # (headers: 项目名称, 项目ID, 邀请日期, 国家, 品牌名称, 项目网址)
    written_url = ws.cell(row=2, column=6).value
    assert written_url == real_url  # NOT the template-built URL


def test_fill_falls_back_to_template_when_url_captured_empty(tmp_path, monkeypatch):
    """For older collection rows without captured URL, template fallback still works."""
    coll = tmp_path / "coll.xlsx"
    track = tmp_path / "track.xlsx"
    _write_collection(coll, [
        _row_dict(项目名="P1", 项目ID="111", 品牌="B1", 国家="美国",
                  region="us_ttp",   # 项目网址 left empty
                  接受时间="2026-05-30T10:00:00"),
    ])
    _make_tracking_xlsx(
        track,
        headers=["项目名称", "项目ID", "邀请日期", "国家", "品牌名称", "项目网址"],
        rows=[],
    )
    monkeypatch.setattr(
        "tiktok_auto.io_excel.paths.resolve_from_root",
        lambda p: tmp_path / p,
    )
    report = fill_tracking_sheet(coll, track, CFG_BASE, dry_run=False)
    wb = openpyxl.load_workbook(track)
    ws = wb.active
    written_url = ws.cell(row=2, column=6).value
    # Template fallback: built from project_id (111) + region (us_ttp)
    assert written_url == "https://ads.tiktok.com/c/111?region=us_ttp"
    # Should also emit a warning about template fallback
    assert any("template" in w for w in report.warnings)


def test_fill_no_captured_url_and_no_template_returns_empty(tmp_path, monkeypatch):
    cfg = {
        "tracking": {
            **CFG_BASE["tracking"],
            "url_format": "",  # template not configured
        }
    }
    coll = tmp_path / "coll.xlsx"
    track = tmp_path / "track.xlsx"
    _write_collection(coll, [
        _row_dict(项目名="P1", 项目ID="111", 品牌="B1", 国家="美国",
                  region="us_ttp", 接受时间="2026-05-30T10:00:00"),
    ])
    _make_tracking_xlsx(
        track,
        headers=["项目名称", "项目ID", "邀请日期", "国家", "品牌名称", "项目网址"],
        rows=[],
    )
    monkeypatch.setattr(
        "tiktok_auto.io_excel.paths.resolve_from_root",
        lambda p: tmp_path / p,
    )
    report = fill_tracking_sheet(coll, track, cfg, dry_run=False)
    wb = openpyxl.load_workbook(track)
    ws = wb.active
    assert (ws.cell(row=2, column=6).value or "") == ""
    assert any("recover-cooperation" in w for w in report.warnings)
