from __future__ import annotations

from pathlib import Path

import pandas as pd

from . import history
from .models import AcceptResult, Creator, ReviewedOrder

REVIEW_COLUMNS = [
    "项目名",
    "品牌",
    "AI 类型",
    "AI 理由",
    "AI 置信度",
    "TikTok 达人类别",
    "国家",
    "语言",
    "名额",
    "剩余时间",
    "描述(中文)",
    "描述(原文)",
    "7日同名次数",
    "accept",
    "notes",
]

CREATOR_COLUMNS = [
    "creator_id",
    "handle",
    "display_name",
    "category",
    "region",
    "active",
    "notes",
]

_TRUTHY = {"y", "yes", "true", "1"}
_FALSY = {"n", "no", "false", "0", ""}


def _to_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in _TRUTHY:
        return True
    if text in _FALSY:
        return False
    raise ValueError(f"Cannot interpret active flag: {value!r}")


def load_creators(path: Path) -> list[Creator]:
    df = pd.read_excel(path, engine="openpyxl", dtype=object)
    missing = [c for c in CREATOR_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            f"Creator workbook {path} is missing columns: {missing}. "
            f"Expected: {CREATOR_COLUMNS}"
        )
    creators: list[Creator] = []
    for row in df.to_dict(orient="records"):
        creators.append(
            Creator(
                creator_id=str(row["creator_id"]).strip(),
                handle=str(row["handle"]).strip(),
                display_name=str(row["display_name"]).strip(),
                category=str(row["category"]).strip(),
                region=str(row["region"]).strip(),
                active=_to_bool(row["active"]),
                notes="" if pd.isna(row["notes"]) else str(row["notes"]).strip(),
            )
        )
    return creators


COLLECTION_COLUMNS = [
    "接受时间",
    "项目名",
    "项目ID",
    "品牌",
    "AI 类型",
    "国家",
    "语言",
    "名额",
    "联系人电子邮件",
    "联系人姓名",
    "电话号码",
    "项目描述(原文)",
    "项目描述(中文)",
    "达人类别",
    "偏好的达人说明",
    "解决方案类型",
    "粉丝性别",
    "粉丝年龄",
    "视频指南",
    "广告授权期限",
    "状态",
    "备注",
]


def read_review_sheet(path: Path) -> list[ReviewedOrder]:
    df = pd.read_excel(path, engine="openpyxl", dtype=object)
    required = {"项目名", "品牌", "accept"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(
            f"Review sheet {path} is missing required columns: {sorted(missing)}"
        )
    reviewed: list[ReviewedOrder] = []
    for record in df.to_dict(orient="records"):
        name_val = record.get("项目名")
        if name_val is None or (isinstance(name_val, float) and pd.isna(name_val)):
            continue
        project_name = str(name_val).strip()
        if not project_name:
            continue

        brand_val = record.get("品牌")
        brand = "" if (brand_val is None or pd.isna(brand_val)) else str(brand_val).strip()

        accept_val = record.get("accept")
        if accept_val is None or pd.isna(accept_val):
            accept_raw = ""
        else:
            accept_raw = str(accept_val).strip().lower()
        if accept_raw in {"y", "yes", "true", "1", "是"}:
            decision = "accept"
        elif accept_raw in {"n", "no", "false", "0", "否"}:
            decision = "reject"
        else:
            decision = "skip"

        notes_val = record.get("notes")
        notes = "" if (notes_val is None or pd.isna(notes_val)) else str(notes_val).strip()

        reviewed.append(
            ReviewedOrder(
                project_name=project_name,
                brand=brand,
                decision=decision,
                notes=notes,
                raw={k: v for k, v in record.items() if not pd.isna(v)},
            )
        )
    return reviewed


def append_to_collection(results: list[AcceptResult], out_path: Path) -> Path:
    rows = [_accept_result_to_row(r) for r in results]
    new_df = pd.DataFrame(rows, columns=COLLECTION_COLUMNS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        existing = pd.read_excel(out_path, engine="openpyxl")
        combined = pd.concat([existing, new_df], ignore_index=True)
    else:
        combined = new_df
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        combined.to_excel(writer, sheet_name="accepted", index=False)
        ws = writer.sheets["accepted"]
        ws.freeze_panes = "A2"
        _style_collection_sheet(ws, len(combined))
    return out_path


def _accept_result_to_row(result: AcceptResult) -> dict:
    raw = result.reviewed.raw
    labels = result.labels
    return {
        "接受时间": (result.accepted_at.isoformat(timespec="seconds")
                  if result.accepted_at else ""),
        "项目名": result.reviewed.project_name,
        "项目ID": result.project_id or "",
        "品牌": result.reviewed.brand,
        "AI 类型": str(raw.get("AI 类型") or ""),
        "国家": str(raw.get("国家") or labels.get("项目国家/地区") or ""),
        "语言": str(raw.get("语言") or labels.get("项目语言") or ""),
        "名额": str(raw.get("名额") or labels.get("项目名额") or ""),
        "联系人电子邮件": labels.get("联系人电子邮件", ""),
        "联系人姓名": labels.get("联系人姓名", ""),
        "电话号码": labels.get("电话号码", ""),
        "项目描述(原文)": str(raw.get("描述(原文)") or labels.get("项目描述") or ""),
        "项目描述(中文)": str(raw.get("描述(中文)") or ""),
        "达人类别": labels.get("达人类别", ""),
        "偏好的达人说明": labels.get("偏好的达人说明", ""),
        "解决方案类型": labels.get("解决方案类型", ""),
        "粉丝性别": labels.get("粉丝性别", ""),
        "粉丝年龄": labels.get("粉丝年龄", ""),
        "视频指南": labels.get("视频指南", ""),
        "广告授权期限": labels.get("广告授权期限", ""),
        "状态": result.status,
        "备注": result.error or result.reviewed.notes,
    }


def _style_collection_sheet(ws, row_count: int) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill

    widths = [18, 22, 18, 14, 12, 10, 10, 8, 26, 12, 14, 50, 50,
              24, 30, 18, 10, 10, 50, 14, 12, 24]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    header_fill = PatternFill("solid", fgColor="305496")
    header_font = Font(bold=True, color="FFFFFF")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    wrap = Alignment(wrap_text=True, vertical="top")
    for row_idx in range(2, row_count + 2):
        for col_letter in ("L", "M", "O", "S"):
            ws[f"{col_letter}{row_idx}"].alignment = wrap


def _resolve_project_name(order: dict) -> str:
    labels = order.get("_labels") or {}
    return str(
        order.get("project_name") or labels.get("项目名称") or ""
    ).strip()


def _resolve_brand(order: dict) -> str:
    labels = order.get("_labels") or {}
    return str(order.get("brand") or labels.get("品牌名称") or "").strip()


def _resolve_country(order: dict) -> str:
    labels = order.get("_labels") or {}
    return str(
        labels.get("项目国家/地区")
        or labels.get("广告投放国家/地区")
        or ""
    ).strip()


def _order_to_review_row(order: dict, history_db: Path | None) -> dict:
    labels = order.get("_labels") or {}
    project_name = _resolve_project_name(order)
    same_count = 0
    if history_db is not None and history_db.exists() and project_name:
        same_count = history.same_name_count_in_window(history_db, project_name, days=7)
    return {
        "项目名": project_name,
        "品牌": _resolve_brand(order),
        "AI 类型": order.get("ai_category") or "",
        "AI 理由": order.get("ai_reason") or "",
        "AI 置信度": order.get("ai_confidence") or "",
        "TikTok 达人类别": labels.get("达人类别", ""),
        "国家": _resolve_country(order),
        "语言": labels.get("项目语言", ""),
        "名额": order.get("required_creators") or labels.get("项目名额", ""),
        "剩余时间": order.get("time_remaining") or "",
        "描述(中文)": order.get("description_zh") or "",
        "描述(原文)": labels.get("项目描述", ""),
        "7日同名次数": same_count,
        "accept": "",
        "notes": "",
    }


def write_review_sheet(
    orders: list[dict], history_db: Path | None, out_path: Path
) -> Path:
    rows = [_order_to_review_row(o, history_db) for o in orders]
    df = pd.DataFrame(rows, columns=REVIEW_COLUMNS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="review", index=False)
        ws = writer.sheets["review"]
        ws.freeze_panes = "A2"
        _style_review_sheet(ws, len(rows))
    return out_path


def _style_review_sheet(ws, row_count: int) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill

    widths = {
        "A": 22, "B": 14, "C": 14, "D": 36, "E": 10, "F": 24,
        "G": 12, "H": 10, "I": 8, "J": 10, "K": 50, "L": 50,
        "M": 12, "N": 10, "O": 24,
    }
    for col, width in widths.items():
        ws.column_dimensions[col].width = width

    header_fill = PatternFill("solid", fgColor="305496")
    header_font = Font(bold=True, color="FFFFFF")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    accept_fill = PatternFill("solid", fgColor="FFF2CC")
    wrap_alignment = Alignment(wrap_text=True, vertical="top")
    for row_idx in range(2, row_count + 2):
        for col_letter in ("K", "L", "D", "O"):
            ws[f"{col_letter}{row_idx}"].alignment = wrap_alignment
        ws[f"N{row_idx}"].fill = accept_fill


def creators_template_dataframe() -> pd.DataFrame:
    sample = [
        {
            "creator_id": "c001",
            "handle": "example_gamer",
            "display_name": "Example Gamer",
            "category": "game",
            "region": "US",
            "active": "Y",
            "notes": "sample row — delete before real use",
        },
        {
            "creator_id": "c002",
            "handle": "example_lifestyle",
            "display_name": "Example Lifestyle",
            "category": "lifestyle",
            "region": "JP",
            "active": "Y",
            "notes": "",
        },
    ]
    return pd.DataFrame(sample, columns=CREATOR_COLUMNS)
