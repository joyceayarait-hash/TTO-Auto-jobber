"""Brand grading lookup loader.

User maintains an xlsx (gitignored) mapping advertiser brand names to a
grade (A/B/C/D) plus optional score & rank. The GUI Review page displays
the grade as a colored chip next to each brand so Y/N decisions are
brand-quality-aware.

Schema (auto-detected to tolerate future column reorders):
- Default sheet name: '品牌评分排名'; if absent, falls back to the first
  sheet in the workbook.
- Header row (row 1) is scanned to find columns containing:
    * '品牌' or 'brand'              → brand-name key       (REQUIRED)
    * '等级' or '评级' or 'grade'    → grade value          (REQUIRED)
    * '评分' or 'score'              → numeric score        (optional)
    * '排名' or 'rank'               → integer rank         (optional)
    * '成功率'                       → 合作成功率 %          (optional, shown in review)
    * '投流率'                       → 投流率 %              (optional, shown in review)

Returned lookup keys are normalized: lower-cased, whitespace-collapsed.
Brand-not-in-table → caller treats as 'NEW'.
File-not-found → loader returns empty dict + warning (graceful degrade).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

_SHEET_NAME_PREFERRED = "品牌评分排名"

_BRAND_HEADER_HINTS    = ("品牌", "brand")
_GRADE_HEADER_HINTS    = ("等级", "评级", "grade")
_SCORE_HEADER_HINTS    = ("评分", "score")
_RANK_HEADER_HINTS     = ("排名", "rank")
_SUCCESS_HEADER_HINTS  = ("成功率", "success")
_DELIVERY_HEADER_HINTS = ("投流率", "delivery")


@dataclass(frozen=True)
class BrandGrade:
    """One row's grading info. Returned by lookup; consumed by GUI chip."""
    grade: str                      # "A" | "B" | "C" | "D" (or raw text)
    score: float | None = None      # numeric overall score
    rank: int | None = None         # 1-based ranking
    success_rate: float | None = None   # 合作成功率 % (0..100)
    delivery_rate: float | None = None  # 投流率 %   (0..100)


def normalize_brand(name: str) -> str:
    """lowercase + collapse whitespace runs. Lookup key + value go through this."""
    if name is None:
        return ""
    s = str(name).strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s


def _find_col(header_row: list, hints: tuple[str, ...]) -> int | None:
    """Return column index whose header contains any hint (case-insensitive)."""
    for i, cell in enumerate(header_row):
        if cell is None:
            continue
        text = str(cell).strip().lower()
        if any(h.lower() in text for h in hints):
            return i
    return None


def load_brand_grades(
    xlsx_path: Path,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, BrandGrade]:
    """
    Read the grading xlsx and return `{normalized_brand: BrandGrade}`.

    Missing file: log a warning, return `{}` (so all brands show NEW).
    Malformed sheet (no brand col / no grade col): raise ValueError so the
      user notices — silently empty dict here would mask a real problem.
    Empty / blank rows in body: skipped silently.
    """
    log = on_progress or (lambda _m: None)

    if not xlsx_path.exists():
        log(f"WARN: brand grades xlsx not found at {xlsx_path}; all brands will show NEW.")
        return {}

    import openpyxl
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)

    if _SHEET_NAME_PREFERRED in wb.sheetnames:
        sheet_name = _SHEET_NAME_PREFERRED
    else:
        sheet_name = wb.sheetnames[0]
        log(
            f"WARN: brand grades xlsx has no sheet named {_SHEET_NAME_PREFERRED!r}; "
            f"falling back to first sheet {sheet_name!r}."
        )
    ws = wb[sheet_name]

    # Script-generated xlsx files often declare a WRONG <dimension> (e.g.
    # "A1") and read_only mode trusts it — yielding a single cell instead of
    # the real table. reset_dimensions() forces openpyxl to scan actual data.
    if hasattr(ws, "reset_dimensions"):
        ws.reset_dimensions()

    # Header row is NOT always row 1 — real-world exports often have a merged
    # title row above the column headers. Scan the first rows until we find a
    # row containing BOTH a brand column and a grade column; data starts after.
    all_rows = list(ws.iter_rows(values_only=True))
    if not all_rows:
        wb.close()
        raise ValueError(f"brand grades sheet {sheet_name!r} is empty")

    header: list | None = None
    brand_col: int | None = None
    grade_col: int | None = None
    header_idx = 0
    scanned: list[list] = []
    for idx, raw in enumerate(all_rows[:10]):
        candidate = list(raw)
        scanned.append(candidate)
        b = _find_col(candidate, _BRAND_HEADER_HINTS)
        g = _find_col(candidate, _GRADE_HEADER_HINTS)
        if b is not None and g is not None:
            header, brand_col, grade_col, header_idx = candidate, b, g, idx
            break
    if header is None or brand_col is None or grade_col is None:
        wb.close()
        raise ValueError(
            f"brand grades sheet {sheet_name!r}: could not find required "
            f"columns in the first {len(scanned)} row(s). Scanned rows were "
            f"{scanned!r}. Need a row containing one of {_BRAND_HEADER_HINTS} "
            f"and one of {_GRADE_HEADER_HINTS}."
        )
    if header_idx > 0:
        log(
            f"Brand grades: header found on row {header_idx + 1} "
            f"(skipped {header_idx} title row(s))."
        )
    rows_iter = iter(all_rows[header_idx + 1:])
    score_col    = _find_col(header, _SCORE_HEADER_HINTS)
    rank_col     = _find_col(header, _RANK_HEADER_HINTS)
    success_col  = _find_col(header, _SUCCESS_HEADER_HINTS)
    delivery_col = _find_col(header, _DELIVERY_HEADER_HINTS)

    def _f(row: list, col: int | None) -> float | None:
        if col is None or col >= len(row) or row[col] is None:
            return None
        try:
            return float(row[col])
        except (TypeError, ValueError):
            return None

    def _i(row: list, col: int | None) -> int | None:
        v = _f(row, col)
        return int(v) if v is not None else None

    out: dict[str, BrandGrade] = {}
    # filter out None (some optional cols may be absent) — keep 0 (it's a valid col index)
    present_cols = [c for c in (brand_col, grade_col, score_col, rank_col,
                                success_col, delivery_col) if c is not None]
    needed_width = max(present_cols) + 1 if present_cols else 0
    for raw in rows_iter:
        row = list(raw) + [None] * max(0, needed_width - len(raw))
        brand_raw = row[brand_col]
        grade_raw = row[grade_col]
        if brand_raw is None or grade_raw is None:
            continue
        brand_key = normalize_brand(brand_raw)
        if not brand_key:
            continue
        grade = str(grade_raw).strip()
        if not grade:
            continue
        out[brand_key] = BrandGrade(
            grade=grade,
            score=_f(row, score_col),
            rank=_i(row, rank_col),
            success_rate=_f(row, success_col),
            delivery_rate=_f(row, delivery_col),
        )

    wb.close()
    log(f"Loaded {len(out)} brand grades from {xlsx_path.name} (sheet {sheet_name!r}).")
    return out


def lookup_grade(brand_name: str, grades: dict[str, BrandGrade]) -> BrandGrade | None:
    """Convenience: normalize + dict lookup. Returns None for NEW brands."""
    if not brand_name or not grades:
        return None
    return grades.get(normalize_brand(brand_name))
