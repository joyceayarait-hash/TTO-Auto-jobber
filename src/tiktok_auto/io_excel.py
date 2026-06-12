from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd

from . import history, paths
from .models import AcceptResult, ReviewedOrder

if TYPE_CHECKING:
    from .match import InvitePlan

REVIEW_COLUMNS = [
    "项目名",
    "品牌",
    "评级",       # G.2d: A/B/C/D from brand-grades.xlsx, or NEW
    "成功率",     # G.2d: 合作成功率 % (from brand-grades.xlsx; blank if unknown)
    "投流率",     # G.2d: 投流率 %     (from brand-grades.xlsx; blank if unknown)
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
    "region",   # M3 区域 slug (us_ttp / eu_ttp / row);process 用它找回应该去哪个区操作
]

INVITE_REPORT_COLUMNS = [
    "项目名",
    "项目ID",
    "国家",
    "AI类型",
    "项目名额",
    "已邀请数",
    "本次计划数",
    "达人handle",
    "达人user_id",
    "达人标签",
    "信用分",
    "匹配层",        # preferred / fallback / —
    "status",        # planned / invited / skipped:... / invite_failed:...
    "备注",
]


COLLECTION_COLUMNS = [
    "接受时间",
    "项目名",
    "项目ID",
    "region",
    "项目网址",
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
        existing = pd.read_excel(out_path, engine="openpyxl", dtype={"项目ID": str})
        combined = pd.concat([existing, new_df], ignore_index=True)
        combined = combined.reindex(columns=COLLECTION_COLUMNS)
    else:
        combined = new_df
    # Dedup by 项目ID: keep the LAST occurrence (newest data wins). Stops
    # repeated process / recover-cooperation runs from piling up duplicates.
    combined["项目ID"] = combined["项目ID"].astype(str).str.strip()
    has_id = combined["项目ID"].astype(bool) & (combined["项目ID"] != "nan")
    deduped = pd.concat([
        combined[has_id].drop_duplicates(subset=["项目ID"], keep="last"),
        combined[~has_id],
    ], ignore_index=True)
    combined = deduped.reindex(columns=COLLECTION_COLUMNS)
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
        "region": result.region or "",
        "项目网址": result.project_url or "",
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

    # Columns: 接受时间/项目名/项目ID/region/项目网址/品牌/AI类型/国家/语言/名额/
    #   联系人邮件/联系人姓名/电话/描述原/描述中/达人类别/偏好/解决方案/性别/年龄/
    #   视频指南/广告授权/状态/备注
    widths = [18, 22, 18, 10, 50, 14, 12, 10, 10, 8, 26, 12, 14, 50, 50,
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
    # After adding 项目网址 at col 5, the previously-wrapped columns M/N/P/T
    # shift right by one → N/O/Q/U.
    for row_idx in range(2, row_count + 2):
        for col_letter in ("N", "O", "Q", "U"):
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


def _order_to_review_row(
    order: dict,
    history_db: Path | None,
    brand_grade_lookup: dict | None = None,
) -> dict:
    """Build one review-table row. If `brand_grade_lookup` is provided
    (dict[normalized_brand, BrandGrade]), fill 评级 + 评分; unknown brands
    get 评级='NEW' so the GUI can flag them for grading."""
    labels = order.get("_labels") or {}
    project_name = _resolve_project_name(order)
    brand = _resolve_brand(order)
    same_count = 0
    if history_db is not None and history_db.exists() and project_name:
        same_count = history.same_name_count_in_window(history_db, project_name, days=7)

    def _fmt_rate(v: float | None) -> str:
        if v is None:
            return ""
        return str(int(v)) if v == int(v) else f"{v:.1f}"

    grade_str = ""
    success_str = ""
    delivery_str = ""
    if brand_grade_lookup is not None:
        from .brand_grades import lookup_grade
        bg = lookup_grade(brand, brand_grade_lookup)
        if bg is None:
            grade_str = "NEW"
        else:
            grade_str = bg.grade
            success_str = _fmt_rate(bg.success_rate)
            delivery_str = _fmt_rate(bg.delivery_rate)

    return {
        "项目名": project_name,
        "品牌": brand,
        "评级": grade_str,
        "成功率": success_str,
        "投流率": delivery_str,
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
        "region": str(order.get("_region_slug") or ""),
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

    # Layout (matches REVIEW_COLUMNS order):
    # A=项目名 B=品牌 C=评级 D=成功率 E=投流率 F=AI 类型 G=AI 理由 H=AI 置信度
    # I=TikTok 达人类别 J=国家 K=语言 L=名额 M=剩余时间
    # N=描述(中文) O=描述(原文) P=7日同名次数 Q=accept R=notes S=region
    widths = {
        "A": 22, "B": 14, "C": 8,  "D": 8,  "E": 8,  "F": 14,
        "G": 36, "H": 10, "I": 24, "J": 12, "K": 10, "L": 8,
        "M": 10, "N": 50, "O": 50, "P": 12, "Q": 10, "R": 24, "S": 10,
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
    center_alignment = Alignment(horizontal="center", vertical="center")
    for row_idx in range(2, row_count + 2):
        # wrap multi-line text columns: AI 理由 / 描述(中文) / 描述(原文) / notes
        for col_letter in ("G", "N", "O", "R"):
            ws[f"{col_letter}{row_idx}"].alignment = wrap_alignment
        # center the grade/rate chip columns for visual balance
        for col_letter in ("C", "D", "E"):
            ws[f"{col_letter}{row_idx}"].alignment = center_alignment
        # yellow-highlight the accept column
        ws[f"Q{row_idx}"].fill = accept_fill


# ---------- M5: fill_tracking_sheet ----------

@dataclass
class FillReport:
    updated: int = 0
    added: int = 0
    skipped_no_id: int = 0
    backup_path: Path | None = None
    warnings: list[str] = field(default_factory=list)
    # per-row detail for GUI diff preview: {"action": "update"|"add", "pk": str, "name": str}
    rows: list[dict] = field(default_factory=list)


class FillError(Exception):
    pass


_DATE_ONLY_PREFIX = "@date_only:"
_PROJECT_URL_MARKER = "@project_url"


def fill_tracking_sheet(
    collection_xlsx: Path,
    tracking_xlsx: Path,
    cfg: dict,
    dry_run: bool = True,
    on_progress: Callable[[str], None] | None = None,
) -> FillReport:
    """
    M5: merge a single M3 collection xlsx into the user's tracking xlsx in-place,
    preserving formulas, formatting, merged cells, and any columns NOT listed
    in cfg['tracking']['column_map']. Always writes a timestamped backup
    before saving (in non-dry-run mode).
    """
    log = on_progress or (lambda _m: None)

    tcfg = cfg.get("tracking") or {}
    primary_key = str(tcfg.get("primary_key") or "项目ID")
    header_row = int(tcfg.get("header_row") or 1)
    column_map: dict[str, str] = dict(tcfg.get("column_map") or {})
    url_format = str(tcfg.get("url_format") or "")
    default_region = str(tcfg.get("default_region") or "us_ttp")
    backup_dir_str = str(tcfg.get("backup_dir") or "data/tracking-backups")

    if not column_map:
        raise FillError("runtime.yaml tracking.column_map is empty — nothing to fill.")

    collection_df = pd.read_excel(collection_xlsx, engine="openpyxl", dtype=object)
    if primary_key not in collection_df.columns:
        raise FillError(
            f"Collection xlsx {collection_xlsx.name} missing primary_key "
            f"column '{primary_key}'. Found columns: {list(collection_df.columns)}"
        )

    from openpyxl import load_workbook
    wb = load_workbook(tracking_xlsx)
    sheet_name = tcfg.get("sheet_name")
    if sheet_name:
        if sheet_name not in wb.sheetnames:
            raise FillError(
                f"Tracking xlsx has no sheet named {sheet_name!r}. "
                f"Available: {wb.sheetnames}"
            )
        ws = wb[sheet_name]
    else:
        ws = wb.active
        if len(wb.sheetnames) > 1:
            log(
                f"WARN: tracking xlsx has {len(wb.sheetnames)} sheets "
                f"({wb.sheetnames}); only the active one ({ws.title!r}) will be "
                f"modified. Set tracking.sheet_name in runtime.yaml to be explicit."
            )

    header_to_col: dict[str, int] = {}
    for cell in ws[header_row]:
        if cell.value is None:
            continue
        name = str(cell.value).strip()
        if name and name not in header_to_col:
            header_to_col[name] = cell.column

    missing: list[str] = []
    if primary_key not in header_to_col:
        missing.append(primary_key)
    for tgt in column_map.keys():
        if tgt not in header_to_col:
            missing.append(tgt)
    if missing:
        raise FillError(
            f"Tracking xlsx {tracking_xlsx.name} (header row {header_row}) is "
            f"missing columns referenced by tracking.column_map: {missing}. "
            "Update runtime.yaml or rename the columns in your tracking sheet."
        )

    pk_col = header_to_col[primary_key]
    pk_index: dict[str, int] = {}
    for r in range(header_row + 1, ws.max_row + 1):
        v = ws.cell(row=r, column=pk_col).value
        if v is None:
            continue
        key = _normalize_pk(v)
        if key:
            pk_index[key] = r

    resolvers = _build_resolvers(column_map, url_format, default_region, primary_key)

    report = FillReport()
    next_append_row = ws.max_row + 1 if ws.max_row >= header_row else header_row + 1

    for _, row in collection_df.iterrows():
        pk_raw = row.get(primary_key)
        if pk_raw is None or (isinstance(pk_raw, float) and pd.isna(pk_raw)):
            report.skipped_no_id += 1
            continue
        if str(pk_raw).strip() == "":
            report.skipped_no_id += 1
            continue
        pk = _normalize_pk(pk_raw)
        if pk in pk_index:
            target_row = pk_index[pk]
            is_update = True
        else:
            target_row = next_append_row
            next_append_row += 1
            pk_index[pk] = target_row
            is_update = False

        for tgt_col_name, resolver in resolvers.items():
            value, warning = resolver(row)
            if warning:
                report.warnings.append(f"pk={pk}: {warning}")
            if is_update and (value is None or value == ""):
                continue
            cell = ws.cell(row=target_row, column=header_to_col[tgt_col_name])
            if isinstance(value, date) and not isinstance(value, datetime):
                cell.value = value
                cell.number_format = "yyyy-mm-dd"
            elif isinstance(value, datetime):
                cell.value = value.date()
                cell.number_format = "yyyy-mm-dd"
            else:
                cell.value = value

        row_name = str(row.get("项目名") or "")
        if is_update:
            report.updated += 1
            report.rows.append({"action": "update", "pk": pk, "name": row_name})
            log(f"UPDATE row {target_row} pk={pk}")
        else:
            report.added += 1
            report.rows.append({"action": "add", "pk": pk, "name": row_name})
            log(f"ADD    row {target_row} pk={pk}")

    if dry_run:
        log(
            f"DRY-RUN: would update {report.updated}, add {report.added}, "
            f"skip {report.skipped_no_id}"
        )
        return report

    backup_dir = paths.resolve_from_root(backup_dir_str)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = backup_dir / f"{tracking_xlsx.stem}.{stamp}.bak.xlsx"
    try:
        shutil.copy2(tracking_xlsx, backup_path)
    except OSError as e:
        raise FillError(f"Backup failed ({e}); aborting fill to preserve original.") from e
    report.backup_path = backup_path
    log(f"Backup → {backup_path}")

    try:
        wb.save(tracking_xlsx)
    except PermissionError as e:
        raise FillError(
            f"Cannot write {tracking_xlsx.name}: looks like it's open in Excel. "
            f"Close the file and retry. Backup preserved at {backup_path}."
        ) from e

    log(
        f"Saved: updated {report.updated}, added {report.added}, "
        f"skipped {report.skipped_no_id}"
    )
    return report


def _normalize_pk(v: object) -> str:
    """Normalize primary key values; coerce 7e18-style floats back to int strings."""
    if isinstance(v, float) and not pd.isna(v) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _build_resolvers(
    column_map: dict[str, str],
    url_format: str,
    default_region: str,
    primary_key: str,
) -> dict[str, Callable[[pd.Series], tuple[object, str]]]:
    out: dict[str, Callable[[pd.Series], tuple[object, str]]] = {}
    for tgt_col, spec in column_map.items():
        spec_str = str(spec).strip()
        if spec_str.startswith(_DATE_ONLY_PREFIX):
            out[tgt_col] = _make_date_resolver(spec_str[len(_DATE_ONLY_PREFIX):])
        elif spec_str == _PROJECT_URL_MARKER:
            out[tgt_col] = _make_url_resolver(primary_key, url_format, default_region)
        elif spec_str.startswith("@"):
            raise FillError(
                f"Unknown column_map marker {spec_str!r} for tracking column {tgt_col!r}."
            )
        else:
            out[tgt_col] = _make_direct_resolver(spec_str)
    return out


def _make_direct_resolver(src_col: str):
    def resolve(row: pd.Series) -> tuple[object, str]:
        if src_col not in row.index:
            return "", f"missing source column '{src_col}' in collection xlsx"
        v = row.get(src_col)
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return "", ""
        if isinstance(v, float) and v.is_integer():
            return str(int(v)), ""
        return str(v).strip(), ""
    return resolve


def _make_date_resolver(src_col: str):
    def resolve(row: pd.Series) -> tuple[object, str]:
        if src_col not in row.index:
            return "", f"missing source column '{src_col}' for date conversion"
        v = row.get(src_col)
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return "", ""
        if isinstance(v, datetime):
            return v.date(), ""
        if isinstance(v, date):
            return v, ""
        s = str(v).strip()
        if not s:
            return "", ""
        try:
            return datetime.fromisoformat(s).date(), ""
        except ValueError:
            pass
        try:
            return datetime.strptime(s[:10], "%Y-%m-%d").date(), ""
        except ValueError:
            return s, f"could not parse {s!r} as a date for column {src_col!r}"
    return resolve


def _make_url_resolver(primary_key: str, url_format: str, default_region: str):
    """
    For each collection row, prefer the REAL detail-page URL captured during
    cooperation navigation (column '项目网址'). Fall back to building from
    url_format template + project_id + region for older rows where capture
    didn't happen.

    TikTok One's URL path uses a different ID than the cooperation-tab
    project_id, so the template fallback often produces wrong URLs — only
    the captured-from-navigation URL is reliable.
    """
    def resolve(row: pd.Series) -> tuple[object, str]:
        # 1. Prefer captured real URL (most accurate)
        real_url = ""
        if "项目网址" in row.index:
            v = row.get("项目网址")
            if v is not None and not (isinstance(v, float) and pd.isna(v)):
                real_url = str(v).strip()
        if real_url:
            return real_url, ""

        # 2. Fall back to template if configured
        if not url_format:
            return "", (
                "no captured 项目网址 in collection; tracking.url_format empty "
                "→ rerun recover-cooperation to populate URLs"
            )
        pid_raw = row.get(primary_key)
        if pid_raw is None or (isinstance(pid_raw, float) and pd.isna(pid_raw)):
            return "", "no project_id; URL not built"
        pid = _normalize_pk(pid_raw)
        if not pid:
            return "", "no project_id; URL not built"
        region_raw = row.get("region") if "region" in row.index else None
        warning = ""
        if (
            region_raw is None
            or (isinstance(region_raw, float) and pd.isna(region_raw))
            or not str(region_raw).strip()
        ):
            region = default_region
            warning = (
                f"region missing in collection row, used default {default_region!r}; "
                f"NOTE: built URL via template — re-run recover-cooperation for accurate URL"
            )
        else:
            region = str(region_raw).strip()
            warning = (
                "URL built via template using project_id (likely wrong vs real URL); "
                "re-run recover-cooperation to capture the real URL"
            )
        return url_format.format(project_id=pid, region=region), warning
    return resolve


# ---------- M4: invite report ----------

def write_invite_report(plans: list[InvitePlan], out_path: Path) -> Path:
    """
    Dump a list of match.InvitePlan into an xlsx report.

    Layout: one row per (project × creator) pair. Projects with empty plans
    (skipped) get one row each with creator fields blank and status set.
    Imported lazily to keep io_excel module free of the match dependency at runtime.
    """
    from .match import InvitePlan as _InvitePlan  # runtime check only

    rows: list[dict] = []
    for plan in plans:
        if not isinstance(plan, _InvitePlan):
            raise TypeError(f"expected InvitePlan, got {type(plan).__name__}")
        if not plan.all_picks:
            rows.append(_invite_row_skeleton(plan) | {
                "本次计划数": 0,
                "status": f"skipped: {plan.skipped_reason}" if plan.skipped_reason else "skipped",
            })
            continue
        for creator in plan.preferred:
            rows.append(_invite_row_skeleton(plan) | {
                "本次计划数": len(plan.all_picks),
                "达人handle": creator.handle,
                "达人user_id": creator.user_id,
                "达人标签": "/".join(sorted(creator.tags)),
                "信用分": creator.credit_score,
                "匹配层": "preferred",
                "status": plan.creator_status.get(creator.handle, "planned"),
            })
        for creator in plan.fallback:
            rows.append(_invite_row_skeleton(plan) | {
                "本次计划数": len(plan.all_picks),
                "达人handle": creator.handle,
                "达人user_id": creator.user_id,
                "达人标签": "/".join(sorted(creator.tags)),
                "信用分": creator.credit_score,
                "匹配层": "fallback",
                "status": plan.creator_status.get(creator.handle, "planned"),
            })

    df = pd.DataFrame(rows, columns=INVITE_REPORT_COLUMNS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="invite", index=False)
        ws = writer.sheets["invite"]
        ws.freeze_panes = "A2"
        _style_invite_report(ws, len(rows))
    return out_path


def _invite_row_skeleton(plan: InvitePlan) -> dict:
    return {
        "项目名": plan.project_name,
        "项目ID": plan.project_id,
        "国家": plan.region_country,
        "AI类型": plan.ai_category,
        "项目名额": plan.original_quota,
        "已邀请数": plan.already_invited_count,
        "本次计划数": 0,
        "达人handle": "",
        "达人user_id": "",
        "达人标签": "",
        "信用分": "",
        "匹配层": "",
        "status": "",
        "备注": "",
    }


def _style_invite_report(ws, row_count: int) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill

    widths = [24, 22, 10, 12, 8, 8, 8, 22, 22, 28, 8, 12, 22, 30]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    header_fill = PatternFill("solid", fgColor="305496")
    header_font = Font(bold=True, color="FFFFFF")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")


CREATOR_POOL_SHEET_COLUMNS = [
    "达人名称",
    "达人国家",
    "User_id",
    "-",
    "信用分",
    "粉丝数",
    "达人垂类",
    "粉丝画像",
    "形象照片",
    "主页链接",
    "主页预览",
    "广告素材1",
    "广告素材2",
    "广告素材3",
    "账号状态",
]


def write_creators_template_workbook(out_path: Path) -> Path:
    """
    Write a multi-sheet creators.xlsx skeleton matching the per-region layout
    the M4 loader expects. One sheet per region in `invite.creator_sheets`
    default. User fills rows in by hand.
    """
    from openpyxl import Workbook

    default_sheets = [
        "美区项目达人", "法区项目达人", "英国项目达人",
        "印尼项目达人", "德国项目达人", "日本项目达人", "越南项目达人",
    ]
    wb = Workbook()
    # Workbook starts with a "Sheet" — rename to first region.
    first = wb.active
    first.title = default_sheets[0]
    first.append(CREATOR_POOL_SHEET_COLUMNS)
    first.append([
        "example_handle", "US", "7000000000000000001", "-", 95, "10K",
        "游戏类", "Male 80%", "", "https://www.tiktok.com/@example_handle",
        "", "", "", "", "",
    ])
    for region in default_sheets[1:]:
        ws = wb.create_sheet(region)
        ws.append(CREATOR_POOL_SHEET_COLUMNS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return out_path
