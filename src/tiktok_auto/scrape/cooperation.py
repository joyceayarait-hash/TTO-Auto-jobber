"""
Cooperation tab harvesting + AI-assisted matching.

The cooperation tab does NOT bubble newly-accepted projects to the top
('更新时间 desc' is no help — other projects with recent status updates
bury fresh accepts). M3 process was failing to match its 14 accepted
rows because we only read the first page and tried exact name match.

This module:
  1. Paginates ALL cooperation pages (safety cap 50 pages).
  2. Heuristic-filters rows that LOOK like fresh accepts:
     - solution_type contains '大规模达人内容'
     - status contains '邀请达人'
     - has a positive 剩余名额 immediately followed by '0' 已邀请
  3. Pairs just-accepted names → candidate rows in two layers:
     - exact name match (cheap, accurate)
     - LLM-assisted match for the leftovers, fed with brand / region /
       ai_category / project_name / project_id signals
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

ProgressCb = Callable[[str], None]

_PROJECT_ID_RE = re.compile(r"\b\d{12,20}\b")
_REGION_QUERY_RE = re.compile(r"[?&]region=([a-zA-Z0-9_-]+)")

# Pagination safety cap — TikTok One pages are typically 20 rows; 50 pages
# = 1000 rows which is far more than any region's daily acceptance volume.
_MAX_PAGES = 50


# ---------- pagination + extraction ----------

def scrape_all_rows(page, on_progress: ProgressCb) -> list[dict]:
    """
    Walk every page of the cooperation tab. Returns one dict per unique row:
      {project_name, project_id, region, cells (all cell texts), page_index}

    Stops when: a page returns no new project_ids, OR the pager 'next' is
    disabled, OR safety cap reached.

    If page 1 has rows but zero project IDs extracted, dumps the raw page
    HTML to data/.devtools-snapshots/ so we can diagnose the layout mismatch.
    """
    page_url = page.url or ""
    default_region = _parse_region(page_url)

    out: list[dict] = []
    seen_ids: set[str] = set()
    for page_idx in range(1, _MAX_PAGES + 1):
        page.wait_for_timeout(400)  # let table render after pager click
        page_rows = _read_visible_rows(page, default_region, page_idx)
        new_in_page = 0
        for r in page_rows:
            if not r["project_id"]:
                continue
            if r["project_id"] in seen_ids:
                continue
            seen_ids.add(r["project_id"])
            out.append(r)
            new_in_page += 1
        on_progress(
            f"    cooperation page {page_idx}: "
            f"{len(page_rows)} rows visible, {new_in_page} new IDs"
        )
        # Suspicious: rows present but no IDs extracted → dump HTML for diagnosis.
        if page_idx == 1 and len(page_rows) > 0 and new_in_page == 0:
            snap = _dump_diagnostic_snapshot(page, default_region or "unknown", "no-ids")
            on_progress(f"    SUSPICIOUS: 0 IDs from {len(page_rows)} rows. HTML dumped to {snap}")
        if new_in_page == 0 and page_idx > 1:
            on_progress(f"    no new rows on page {page_idx}; stopping pagination.")
            break
        if not _click_next_page(page, on_progress):
            on_progress(f"    no enabled next button after page {page_idx}; done.")
            break
    return out


def _dump_diagnostic_snapshot(page, region_hint: str, tag: str) -> Path:
    """Save current page HTML to data/.devtools-snapshots/ for offline diagnosis."""
    from datetime import datetime as _dt

    from .. import paths

    snap_dir = paths.data_path(".devtools-snapshots")
    snap_dir.mkdir(parents=True, exist_ok=True)
    ts = _dt.now().strftime("%Y-%m-%d-%H%M%S")
    out = snap_dir / f"{ts}-coop-{region_hint}-{tag}.html"
    try:
        html = page.content()
    except Exception as exc:
        html = f"<!-- snapshot capture failed: {exc} -->"
    out.write_text(html, encoding="utf-8")
    return out


def dump_coop_rows_snapshot(rows: list[dict], tag: str) -> Path | None:
    """Dump coop rows as JSON to data/.devtools-snapshots/ for diagnosis. Returns path."""
    if not rows:
        return None
    from datetime import datetime as _dt

    from .. import paths

    snap_dir = paths.data_path(".devtools-snapshots")
    snap_dir.mkdir(parents=True, exist_ok=True)
    ts = _dt.now().strftime("%Y-%m-%d-%H%M%S")
    out = snap_dir / f"{ts}-coop-rows-{tag}.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def _read_visible_rows(page, default_region: str, page_idx: int) -> list[dict]:
    rows = page.locator("tr.byted-Table-Row").all()
    rows = [r for r in rows if r.locator("td.byted-Table-Cell").count() > 0]
    out: list[dict] = []
    for r in rows:
        cells = r.locator("td.byted-Table-Cell").all()
        cell_texts = [(c.text_content() or "").strip() for c in cells]
        first_text = cell_texts[0] if cell_texts else ""
        m = _PROJECT_ID_RE.search(first_text)
        project_id = m.group(0) if m else ""
        project_name = _PROJECT_ID_RE.sub("", first_text).strip()
        region = _extract_region_from_row(r) or default_region
        out.append({
            "project_name": project_name,
            "project_id": project_id,
            "region": region,
            "cells": cell_texts,
            "page_index": page_idx,
        })
    return out


def _click_next_page(page, on_progress: ProgressCb) -> bool:
    """
    Click byted's pager 'next' (right-arrow) item. Returns False if the
    item is missing or disabled (last page).
    """
    pager_items = page.locator("li.byted-pager-item").all()
    if not pager_items:
        return False
    # 'next' is the last item containing a right-arrow icon
    next_item = None
    for item in reversed(pager_items):
        if item.locator(".byted-icon-right").count() > 0:
            next_item = item
            break
    if next_item is None:
        return False
    cls = next_item.get_attribute("class") or ""
    if "byted-pager-item-disabled" in cls:
        return False
    try:
        next_item.click(timeout=3000)
        return True
    except Exception as exc:
        on_progress(f"    next-page click failed: {exc}")
        return False


# ---------- heuristic filter ----------

def filter_fresh_accept_candidates(coop_rows: list[dict]) -> list[dict]:
    """
    Narrow to rows that LOOK like newly-accepted, no-creators-invited-yet:
      - one cell contains '大规模达人内容'
      - one cell contains '邀请达人' (status)
      - has adjacent cells with [positive int, '0'] = [剩余名额 > 0, 已邀请 = 0]
    """
    out: list[dict] = []
    for r in coop_rows:
        cells = r.get("cells") or []
        joined = " | ".join(cells)
        if "大规模达人内容" not in joined:
            continue
        if "邀请达人" not in joined:
            continue
        if not _has_remaining_with_no_invites(cells):
            continue
        out.append(r)
    return out


def _has_remaining_with_no_invites(cells: list[str]) -> bool:
    """Scan adjacent cell pairs for (positive int, '0' or empty)."""
    for i in range(len(cells) - 1):
        a, b = cells[i].strip(), cells[i + 1].strip()
        if a.isdigit() and int(a) > 0 and b in ("0", "", "--"):
            return True
    return False


# ---------- two-layer matching ----------

def match_exact(
    accepted_names: list[str],
    coop_rows: list[dict],
) -> dict[int, int | None]:
    """Pair-by-exact-name. Returns {accepted_index: coop_index or None}."""
    used: set[int] = set()
    out: dict[int, int | None] = {}
    for ai, name in enumerate(accepted_names):
        chosen: int | None = None
        name_clean = name.strip()
        if not name_clean:
            out[ai] = None
            continue
        for ci, row in enumerate(coop_rows):
            if ci in used:
                continue
            if row.get("project_name", "").strip() == name_clean:
                chosen = ci
                used.add(ci)
                break
        out[ai] = chosen
    return out


def match_with_ai(
    accepted_meta: list[dict],
    coop_rows: list[dict],
    provider,
    on_progress: ProgressCb,
    cost_log: Path | None = None,
    max_attempts: int = 2,
) -> dict[int, int | None]:
    """
    Ask the LLM to pair accepted items (each with name + brand + ai_category
    + region) to cooperation candidate rows.

    Retries up to `max_attempts` times on empty response or invalid JSON
    (DeepSeek occasionally returns '' on transient errors). Returns None for
    each accepted item if every attempt fails.

    Caller should typically call this AFTER `match_exact` for the leftovers,
    not on the full list — keeps prompts small and pairings auditable.
    """
    if not accepted_meta or not coop_rows:
        return {i: None for i in range(len(accepted_meta))}

    # Cap candidates at 26 so we can label A..Z (single letters → simple parsing).
    cands = coop_rows[:26]

    accepted_lines = "\n".join(
        f"{i + 1}. name={a.get('name', '')!r}, brand={a.get('brand', '')!r}, "
        f"ai_category={a.get('ai_category', '')!r}, region={a.get('region', '')!r}"
        for i, a in enumerate(accepted_meta)
    )
    # Cells trimmed to 6 entries — enough for brand/region/status/quota signals
    # without flooding the LLM with noise (long descriptions, video guides).
    cand_lines = "\n".join(
        f"{chr(65 + i)}. project_name={c.get('project_name', '')!r}, "
        f"project_id={c.get('project_id', '')!r}, region={c.get('region', '')!r}, "
        f"cells={[str(s)[:60] for s in c.get('cells', [])[:6]]}"
        for i, c in enumerate(cands)
    )
    system = (
        "You match newly-accepted TikTok One projects to their cooperation-tab "
        "rows. Project names may differ (truncation, suffix, brand prefix, "
        "translation). Use brand + region + ai_category + cell contents "
        "(status, remaining slots, time remaining like '20h') as signals. "
        "MAKE A BEST GUESS when brand or region matches strongly even if the "
        "project name is different — many cooperation entries don't keep the "
        "original 邀请-tab name verbatim. Return \"none\" ONLY when no candidate "
        "has any brand/region/category overlap."
    )
    user = (
        f"JUST ACCEPTED (find each in cooperation):\n{accepted_lines}\n\n"
        f"COOPERATION CANDIDATES:\n{cand_lines}\n\n"
        "For each numbered accepted item, identify the matching cooperation "
        "letter (A/B/C/...) or \"none\".\n"
        "Output STRICT JSON only, no prose, no markdown. Example: "
        '{"1": "A", "2": "none", "3": "B"}'
    )
    on_progress(
        f"  AI-pairing: {len(accepted_meta)} accepted × {len(cands)} candidates"
    )

    last_err = ""
    for attempt in range(max(1, max_attempts)):
        response = provider.complete(system=system, user=user, max_tokens=512)
        if cost_log is not None:
            from ..llm.cost import record
            record(cost_log, response, purpose="coop_match")

        text = (response.text or "").strip()
        if text.startswith("```"):
            lines = text.splitlines()
            text = "\n".join(
                lines[1:-1] if lines and lines[-1].startswith("```") else lines[1:]
            ).strip()
        if not text:
            last_err = "empty response"
            suffix = "retrying" if attempt + 1 < max_attempts else "final"
            on_progress(f"  AI attempt {attempt + 1}: empty ({suffix})")
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            last_err = f"JSON parse failed ({e})"
            on_progress(
                f"  AI attempt {attempt + 1}: {last_err}; raw: {response.text[:200]!r}"
            )
            continue

        out: dict[int, int | None] = {}
        for i in range(len(accepted_meta)):
            val = data.get(str(i + 1))
            if not isinstance(val, str) or val.strip().lower() == "none":
                out[i] = None
                continue
            letter = val.strip().upper()[:1]
            if not letter.isalpha():
                out[i] = None
                continue
            idx = ord(letter) - 65
            out[i] = idx if 0 <= idx < len(cands) else None
        return out

    on_progress(f"  AI pairing failed after {max_attempts} attempts: {last_err}")
    return {i: None for i in range(len(accepted_meta))}


# ---------- shared helpers ----------

def _parse_region(url: str) -> str:
    if not url:
        return ""
    m = _REGION_QUERY_RE.search(url)
    return m.group(1) if m else ""


def _extract_region_from_row(row) -> str:
    links = row.locator("a[href*='region=']").all()
    for link in links:
        href = link.get_attribute("href") or ""
        m = _REGION_QUERY_RE.search(href)
        if m:
            return m.group(1)
    return ""
