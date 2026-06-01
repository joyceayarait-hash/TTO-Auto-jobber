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

# Match 12-20 digit project IDs even when glued to letters (e.g.
# 'Heiress7579191084698451981' from Playwright text_content() which omits
# inter-element separators). Lookbehind/lookahead ensure we don't match a
# substring of a longer numeric token.
_PROJECT_ID_RE = re.compile(r"(?<!\d)\d{12,20}(?!\d)")
_REGION_QUERY_RE = re.compile(r"[?&]region=([a-zA-Z0-9_-]+)")

# Pagination safety cap — TikTok One pages are typically 20 rows; 50 pages
# = 1000 rows which is far more than any region's daily acceptance volume.
_MAX_PAGES = 50


# ---------- pagination + extraction ----------

def scrape_all_rows(
    page,
    on_progress: ProgressCb,
    target_names: set[str] | None = None,
) -> list[dict]:
    """
    Walk pages of the cooperation tab. Returns one dict per unique row:
      {project_name, project_id, region, cells (all cell texts), page_index}

    Early-stop conditions (whichever comes first):
      - All `target_names` matched by exact project_name (best case: page 1)
      - 2 consecutive pages with zero new project_ids
      - Pager 'next' button disabled (last page)
      - _MAX_PAGES safety cap

    If page 1 has rows but zero project IDs extracted, dumps the raw page
    HTML to data/.devtools-snapshots/ so we can diagnose the layout mismatch.
    """
    page_url = page.url or ""
    default_region = _parse_region(page_url)
    targets = {t.strip() for t in (target_names or set()) if t and t.strip()}

    # Wait for the first data row to actually render before starting. After
    # page.goto + tab-click + sort-click, the table is loading async and a
    # premature read returns 0 rows.
    try:
        page.wait_for_selector(
            "tr.byted-Table-Row td.byted-Table-Cell", timeout=6000,
        )
    except Exception:
        on_progress(
            "    no data rows after 6s wait — cooperation may be empty for this region."
        )

    out: list[dict] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    prev_first_text = ""
    consecutive_empty_pages = 0
    for page_idx in range(1, _MAX_PAGES + 1):
        # Wait for the first row's first-cell text to change (= new page loaded).
        if page_idx == 1:
            page.wait_for_timeout(400)  # small settle; wait_for_selector above did the heavy lift
        else:
            _wait_for_first_row_text_change(page, prev_first_text)

        page_rows = _read_visible_rows(page, default_region, page_idx)
        new_in_page = 0
        for r in page_rows:
            if r["project_name"]:
                seen_names.add(r["project_name"].strip())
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
        if page_idx == 1 and len(page_rows) > 0 and new_in_page == 0:
            snap = _dump_diagnostic_snapshot(page, default_region or "unknown", "no-ids")
            on_progress(
                f"    SUSPICIOUS: 0 IDs from {len(page_rows)} rows. HTML dumped to {snap}"
            )

        # Early-stop: if all target_names matched by exact name, don't keep
        # paginating through dozens of pages of old projects.
        if targets and targets.issubset(seen_names):
            on_progress(
                f"    All {len(targets)} target name(s) found by page {page_idx}; stopping early."
            )
            break

        # Stop after 2 consecutive empty pages (allow one transient blank).
        if new_in_page == 0:
            consecutive_empty_pages += 1
            if consecutive_empty_pages >= 2 and page_idx > 1:
                on_progress(
                    f"    {consecutive_empty_pages} consecutive empty pages; stopping."
                )
                break
        else:
            consecutive_empty_pages = 0

        # Capture first row text before clicking, so next iteration's wait
        # can detect the page change.
        prev_first_text = page_rows[0]["cells"][0] if page_rows and page_rows[0]["cells"] else ""

        if not _click_next_page(page, on_progress):
            on_progress(f"    no enabled next button after page {page_idx}; done.")
            break
    return out


def _wait_for_first_row_text_change(page, prev_first_text: str, timeout_ms: int = 3000) -> None:
    """
    Wait up to `timeout_ms` for the first data row's first-cell text to differ
    from `prev_first_text`. Falls back to a static 1500ms sleep on timeout.
    """
    if not prev_first_text:
        page.wait_for_timeout(800)
        return
    js = (
        "(prev) => {"
        "  const rows = document.querySelectorAll('tr.byted-Table-Row');"
        "  for (const r of rows) {"
        "    const cell = r.querySelector('td.byted-Table-Cell');"
        "    if (cell && (cell.textContent || '').trim() !== prev) return true;"
        "  }"
        "  return false;"
        "}"
    )
    try:
        page.wait_for_function(js, arg=prev_first_text, timeout=timeout_ms)
    except Exception:
        page.wait_for_timeout(1500)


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


_NAME_TRAILING_SEPARATORS = " \t\n|·•・/-"


def _read_visible_rows(page, default_region: str, page_idx: int) -> list[dict]:
    rows = page.locator("tr.byted-Table-Row").all()
    rows = [r for r in rows if r.locator("td.byted-Table-Cell").count() > 0]
    out: list[dict] = []
    for r in rows:
        cells = r.locator("td.byted-Table-Cell").all()
        cell_texts = [(c.text_content() or "").strip() for c in cells]
        first_text = cell_texts[0] if cell_texts else ""
        m = _PROJECT_ID_RE.search(first_text)
        if m:
            project_id = m.group(0)
            # Project name = everything before the ID; strip trailing pipes /
            # bullets / hyphens that the cell layout uses as separators.
            project_name = first_text[: m.start()].strip(_NAME_TRAILING_SEPARATORS).strip()
        else:
            project_id = ""
            project_name = first_text.strip()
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
    debug_dump_dir: Path | None = None,
) -> dict[int, int | None]:
    """
    Ask the LLM to pair accepted items (each with name + brand + ai_category
    + region + time_remaining) to cooperation candidate rows.

    Uses TIME REMAINING as a strong signal: newly-accepted projects have
    ~2 days remaining (format like '2D 19h'), older projects much less.

    Retries up to `max_attempts` times on empty response or invalid JSON.
    When `debug_dump_dir` is provided, every attempt's full system / user /
    response is dumped to a timestamped file so transient failures can be
    audited offline.
    """
    if not accepted_meta or not coop_rows:
        return {i: None for i in range(len(accepted_meta))}

    # Cap candidates at 26 so we can label A..Z (single letters → simple parsing).
    cands = coop_rows[:26]

    accepted_lines = "\n".join(
        f"{i + 1}. name={a.get('name', '')!r}, brand={a.get('brand', '')!r}, "
        f"ai_category={a.get('ai_category', '')!r}, region={a.get('region', '')!r}, "
        f"time_remaining={a.get('time_remaining', '')!r}"
        for i, a in enumerate(accepted_meta)
    )
    # Cells trimmed to 6 entries — enough for brand/region/status/quota/time
    # signals without flooding the LLM with noise (long descriptions, guides).
    cand_lines = "\n".join(
        f"{chr(65 + i)}. project_name={c.get('project_name', '')!r}, "
        f"project_id={c.get('project_id', '')!r}, region={c.get('region', '')!r}, "
        f"cells={[str(s)[:60] for s in c.get('cells', [])[:6]]}"
        for i, c in enumerate(cands)
    )
    system = (
        "You match newly-accepted TikTok One projects to their cooperation-tab "
        "rows. Project names may differ (truncation, suffix, brand prefix, "
        "translation). Use ALL signals: brand + region + ai_category + cell "
        "contents AND ESPECIALLY TIME REMAINING. Newly-accepted projects show "
        "time like '2D 19h' or 'in 2D 5h' (about 48h left). Older projects "
        "show '12h', '5h', or already past — those are NOT today's accepts. "
        "MAKE A BEST GUESS when brand+region+time-remaining match strongly even "
        "if project name differs. Return \"none\" ONLY when no candidate "
        "matches on brand/region AND has a fresh time-remaining signature."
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

        # Always dump prompt + response for offline audit (success or fail)
        if debug_dump_dir is not None:
            _dump_ai_call(debug_dump_dir, attempt + 1, system, user, response, on_progress)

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


def _dump_ai_call(
    debug_dir: Path,
    attempt: int,
    system: str,
    user: str,
    response,
    on_progress: ProgressCb,
) -> None:
    """Dump full prompt + response of one AI call to a timestamped file."""
    try:
        import datetime as _dt
        debug_dir.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y-%m-%d-%H%M%S")
        path = debug_dir / f"{stamp}-ai-coop-match-attempt{attempt}.txt"
        body = (
            f"=== model={getattr(response, 'model', '?')}, "
            f"provider={getattr(response, 'provider', '?')}, "
            f"input_tokens={getattr(response, 'input_tokens', '?')}, "
            f"output_tokens={getattr(response, 'output_tokens', '?')} ===\n\n"
            f"=== SYSTEM PROMPT ===\n{system}\n\n"
            f"=== USER PROMPT ===\n{user}\n\n"
            f"=== RESPONSE (len={len(response.text or '')}) ===\n"
            f"{response.text!r}\n"
        )
        path.write_text(body, encoding="utf-8")
        on_progress(f"    AI debug dump → {path}")
    except Exception as e:
        on_progress(f"    AI debug dump failed: {e}")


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
