from __future__ import annotations

import random
import re
from collections.abc import Callable
from datetime import datetime

from .. import paths
from ..config import ConfigError
from ..config import require_str as _require_str
from ..llm import make_provider_from_cfg
from ..models import AcceptResult, ReviewedOrder
from . import cooperation
from .browser import headed_chromium
from .regions import slug_index

ProgressCb = Callable[[str], None]
LoginWaitCb = Callable[[], None]
ManualStepCb = Callable[[str], None]


class AcceptError(Exception):
    pass


_PROJECT_ID_RE = re.compile(r"\b\d{12,20}\b")
_REGION_QUERY_RE = re.compile(r"[?&]region=([a-zA-Z0-9_-]+)")


def _noop(*_a, **_k) -> None:
    pass


def match_cooperation_rows(
    accepted_names: list[str],
    cooperation_rows: list[dict],
) -> list[tuple[int, int | None]]:
    """
    Pure function: pair each accepted name with a cooperation row index.

    Strategy: cooperation rows are assumed sorted by 更新时间 descending (newest
    first), so the most-recently-accepted project should be cooperation_rows[0],
    second-most-recent at [1], etc. We match by name within the candidate set.

    Returns list of (accepted_index, cooperation_index_or_None). Unmatched names
    get None — caller can mark them as "unmatched" for human follow-up.
    """
    used: set[int] = set()
    pairings: list[tuple[int, int | None]] = []
    for ai, name in enumerate(accepted_names):
        match_idx: int | None = None
        for ci, row in enumerate(cooperation_rows):
            if ci in used:
                continue
            if row.get("project_name", "").strip() == name.strip():
                match_idx = ci
                used.add(ci)
                break
        pairings.append((ai, match_idx))
    return pairings


def _click_tab(page, tab_text: str, on_progress: ProgressCb) -> bool:
    """Click a tab by its label text; returns True if the tab is active afterwards."""
    try:
        page.locator(".byted-tab-bar-item").first.wait_for(state="visible", timeout=8000)
    except Exception:
        on_progress(
            f"WARN: .byted-tab-bar-item not loaded within 8s; cannot auto-click '{tab_text}'."
        )
        return False
    tab = page.locator(".byted-tab-bar-item").filter(has_text=tab_text).first
    if tab.count() == 0:
        on_progress(f"WARN: tab '{tab_text}' not found in .byted-tab-bar.")
        return False
    cls_before = tab.get_attribute("class") or ""
    if "byted-tab-bar-item-active" in cls_before:
        on_progress(f"Already on '{tab_text}' tab.")
        return True
    try:
        tab.click(timeout=5000)
    except Exception as exc:
        on_progress(f"WARN: click on '{tab_text}' tab failed: {exc}")
        return False
    page.wait_for_timeout(800)
    cls_after = tab.get_attribute("class") or ""
    ok = "byted-tab-bar-item-active" in cls_after
    on_progress(
        f"Switched to '{tab_text}' tab." if ok
        else f"WARN: '{tab_text}' tab did not become active after click."
    )
    return ok


_ACTION_TO_STATUS = {"接受": "accepted", "拒绝": "rejected"}


def process_decisions(
    reviewed: list[ReviewedOrder],
    cfg: dict,
    on_progress: ProgressCb = _noop,
    on_login_ready: LoginWaitCb = _noop,
    on_manual_step: ManualStepCb = _noop,
    labels_by_name: dict[str, dict] | None = None,
) -> list[AcceptResult]:
    """
    Multi-region browser flow:
      1. Group `reviewed` by region slug (from review xlsx 'region' column).
      2. Open ONE browser session, wait for login once.
      3. For each region with actionable rows: navigate to that region URL,
         click 邀请 tab, accept/reject rows, click 合作 tab, capture details.

    Rows whose region slug isn't in `scrape.regions` (or is blank, e.g. old
    review xlsx from single-region era) fall back to the first configured
    region — back-compat for pre-multi-region installs.
    """
    user_data_dir = paths.resolve_from_root(_require_str(cfg, "scrape", "user_data_dir"))
    timeout_ms = int((cfg.get("scrape") or {}).get("page_timeout_sec", 30)) * 1000

    slug_map = slug_index(cfg)
    if not slug_map:
        raise AcceptError("no regions configured in runtime.yaml (scrape.regions / start_url)")
    grouped = _group_reviewed_by_region(reviewed, slug_map)

    actionable_total = sum(
        len([r for r in rows if r.decision in ("accept", "reject")])
        for *_, rows in grouped
    )
    if actionable_total == 0:
        on_progress("Nothing marked accept=Y or accept=N. Nothing to do.")
        return []

    first_url = grouped[0][1]
    all_results: list[AcceptResult] = []

    with headed_chromium(user_data_dir, first_url, timeout_ms) as (_ctx, page):
        on_progress(f"Browser opened at {first_url}.")
        on_login_ready()

        for region_idx, (display, url, slug, region_rows) in enumerate(grouped, 1):
            actionable = [r for r in region_rows if r.decision in ("accept", "reject")]
            if not actionable:
                on_progress(
                    f"\n--- region {display} ({slug}): no actionable rows; skipping. ---"
                )
                continue
            on_progress(
                f"\n=== region {region_idx}/{len(grouped)}: "
                f"{display} ({slug}) — {len(actionable)} actionable rows ==="
            )
            if region_idx > 1 or _parse_region(page.url) != slug:
                page.goto(url)
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    page.wait_for_timeout(1500)

            region_results = _process_one_region(
                page, actionable, cfg, on_progress, on_manual_step,
                labels_by_name=labels_by_name,
            )
            all_results.extend(region_results)

    return all_results


def _process_one_region(
    page,
    actionable: list[ReviewedOrder],
    cfg: dict,
    on_progress: ProgressCb,
    on_manual_step: ManualStepCb,
    labels_by_name: dict[str, dict] | None = None,
) -> list[AcceptResult]:
    """Single-region: accept/reject loop + cooperation capture for matched."""
    accept_cfg = cfg.get("accept") or {}
    delay_min = float(accept_cfg.get("delay_min_sec", 2))
    delay_max = float(accept_cfg.get("delay_max_sec", 5))

    if not _click_tab(page, "邀请", on_progress):
        on_manual_step("Click the '邀请' tab in the browser, then press Enter.")
    page.wait_for_timeout(500)

    on_progress(
        f"  Processing {len(actionable)} decisions "
        f"({sum(1 for r in actionable if r.decision == 'accept')} accept, "
        f"{sum(1 for r in actionable if r.decision == 'reject')} reject)..."
    )
    results: list[AcceptResult] = []
    for i, ro in enumerate(actionable, 1):
        action = "接受" if ro.decision == "accept" else "拒绝"
        res = _execute_action_in_row(page, ro, action, on_progress, i, len(actionable))
        results.append(res)
        _random_sleep(page, delay_min, delay_max)

    accepted = [r for r in results if r.status == "accepted"]
    if not accepted:
        on_progress("  No accepts succeeded in this region. Skipping cooperation capture.")
        return results

    capture_cooperation(
        page, accepted, cfg, on_progress, on_manual_step,
        labels_by_name=labels_by_name,
    )
    return results


def capture_cooperation(
    page,
    accepted: list[AcceptResult],
    cfg: dict,
    on_progress: ProgressCb,
    on_manual_step: ManualStepCb,
    labels_by_name: dict[str, dict] | None = None,
) -> None:
    """
    For a list of just-accepted (or recovery-mode 'should-be-accepted')
    AcceptResults, paginate the cooperation tab and AI-pair them to coop rows
    to recover project_id + region. Mutates each AcceptResult in place.

    Drawer re-capture is intentionally NOT done — M1 scrape already extracted
    the full label set. Pass them via `labels_by_name = {project_name: _labels}`
    to fill AcceptResult.labels. Without that mapping, label-derived collection
    fields will be empty (project_id + region still populated, so M5 still works
    against the project_id key).

    Reusable from process_decisions AND from the recover-cooperation CLI.
    """
    if not accepted:
        return

    if not _click_tab(page, "合作", on_progress):
        on_manual_step(
            "Click the '合作' tab in the browser, then press Enter to continue."
        )

    _sort_cooperation_by_update_desc(page, on_progress)
    page.wait_for_timeout(1500)

    on_progress(f"  Scanning cooperation tab (all pages) for {len(accepted)} accepts…")
    target_names = {r.reviewed.project_name for r in accepted}
    all_coop = cooperation.scrape_all_rows(page, on_progress, target_names=target_names)
    on_progress(f"  Captured {len(all_coop)} unique cooperation rows total.")

    region_tag = (accepted[0].reviewed.raw.get("region") or "unknown")
    candidates = cooperation.filter_fresh_accept_candidates(all_coop)
    if not candidates:
        on_progress(
            "  WARN: heuristic filter narrowed to 0 candidates; falling back to all rows."
        )
        candidates = all_coop
    else:
        on_progress(f"  {len(candidates)} candidate rows after heuristic filter.")

    # Layer 1: exact name match
    accepted_names = [r.reviewed.project_name for r in accepted]
    exact_pairings = cooperation.match_exact(accepted_names, candidates)
    matched_count = sum(1 for v in exact_pairings.values() if v is not None)
    on_progress(f"  Exact-name match: {matched_count}/{len(accepted)}.")

    # Layer 2: AI for the leftovers
    leftover_indices = [ai for ai, ci in exact_pairings.items() if ci is None]
    used_coop = {ci for ci in exact_pairings.values() if ci is not None}
    remaining_candidates_indices = [i for i in range(len(candidates)) if i not in used_coop]
    remaining_candidates = [candidates[i] for i in remaining_candidates_indices]

    final_pairings: dict[int, int | None] = dict(exact_pairings)
    if leftover_indices and remaining_candidates:
        try:
            provider = make_provider_from_cfg(cfg)
            cost_log = paths.resolve_from_root(
                (cfg.get("paths") or {}).get("llm_cost_log") or "data/llm-cost.jsonl"
            )
            ai_input = []
            for ai in leftover_indices:
                ro = accepted[ai].reviewed
                ai_input.append({
                    "name": ro.project_name,
                    "brand": ro.brand,
                    "ai_category": str(ro.raw.get("AI 类型") or ""),
                    "region": str(ro.raw.get("region") or ""),
                })
            ai_pairings = cooperation.match_with_ai(
                ai_input, remaining_candidates, provider, on_progress, cost_log,
            )
            for ai_pos, cand_pos in ai_pairings.items():
                accepted_idx = leftover_indices[ai_pos]
                if cand_pos is None:
                    final_pairings[accepted_idx] = None
                else:
                    final_pairings[accepted_idx] = remaining_candidates_indices[cand_pos]
            ai_matched = sum(1 for v in ai_pairings.values() if v is not None)
            on_progress(f"  AI-pair match: +{ai_matched}/{len(leftover_indices)}.")
        except ConfigError as e:
            on_progress(f"  AI pairing skipped (no LLM): {e}")

    # Apply pairings + fill labels from scrape JSON if provided
    labels_by_name = labels_by_name or {}
    final_matched = sum(1 for v in final_pairings.values() if v is not None)
    if final_matched == 0 and all_coop:
        snap = cooperation.dump_coop_rows_snapshot(all_coop, region_tag)
        if snap:
            on_progress(
                f"  DEBUG: 0 matches in this region. Coop rows dumped to {snap} "
                f"— paste it back for diagnosis."
            )
    for ai, ci in final_pairings.items():
        result = accepted[ai]
        if ci is None:
            result.status = "unmatched"
            result.error = (
                "Cooperation match failed after exact + AI pairing. "
                "Check the cooperation tab manually for the project ID."
            )
            continue
        coop = candidates[ci]
        result.project_id = coop.get("project_id", "")
        result.region = coop.get("region", "")
        # Recover labels from M1 scrape JSON when available
        name_key = result.reviewed.project_name.strip()
        fallback_labels = labels_by_name.get(name_key) or {}
        result.labels = fallback_labels
        result.status = "matched" if fallback_labels else "matched_no_detail"
        on_progress(
            f"  Matched '{result.reviewed.project_name}' -> "
            f"ID {result.project_id} (labels: {len(result.labels)})"
        )


def _group_reviewed_by_region(
    reviewed: list[ReviewedOrder],
    slug_map: dict[str, tuple[str, str]],
) -> list[tuple[str, str, str, list[ReviewedOrder]]]:
    """
    Group `reviewed` by region slug (from raw['region']). Rows with missing /
    unrecognized region go to the first configured region (back-compat).

    Returns list of (display, url, slug, [rows]) in slug_map iteration order
    so the user sees a stable, yaml-driven region sequence.
    """
    if not slug_map:
        return []
    fallback_slug = next(iter(slug_map.keys()))
    by_slug: dict[str, list[ReviewedOrder]] = {}
    for r in reviewed:
        raw_slug = str(r.raw.get("region") or "").strip().lower()
        slug = raw_slug if raw_slug in slug_map else fallback_slug
        by_slug.setdefault(slug, []).append(r)
    return [
        (display, url, slug, by_slug.get(slug, []))
        for slug, (display, url) in slug_map.items()
    ]


def _execute_action_in_row(
    page,
    reviewed_order: ReviewedOrder,
    action_text: str,
    on_progress: ProgressCb,
    i: int,
    total: int,
) -> AcceptResult:
    """action_text is '接受' or '拒绝' — drives both the row button and the success label."""
    name = reviewed_order.project_name
    success_status = _ACTION_TO_STATUS.get(action_text, "failed")
    rows = page.locator("tr.byted-Table-Row").all()
    row = _find_row_by_name(rows, name)
    if row is None:
        on_progress(f"[{action_text} {i}/{total}] NOT FOUND {name}")
        return AcceptResult(reviewed=reviewed_order, status="not_found")

    try:
        action_btn = row.locator(f"button:has-text('{action_text}')").first
        action_btn.click(timeout=10000)
        popover = page.locator(".byted-popover.byted-popover-show").last
        popover.wait_for(state="visible", timeout=5000)
        confirm_btn = popover.locator("button.byted-confirm-ok")
        confirm_btn.click(timeout=5000)
        popover.wait_for(state="hidden", timeout=8000)
        on_progress(f"[{action_text} {i}/{total}] OK {name}")
        return AcceptResult(
            reviewed=reviewed_order,
            status=success_status,
            accepted_at=datetime.now(),
        )
    except Exception as exc:
        on_progress(f"[{action_text} {i}/{total}] FAIL {name}: {exc}")
        return AcceptResult(reviewed=reviewed_order, status="failed", error=str(exc))


def _find_row_by_name(rows: list, name: str):
    for r in rows:
        if r.locator("td.byted-Table-Cell").count() == 0:
            continue
        first_cell = r.locator("td.byted-Table-Cell").first
        cell_text = (first_cell.text_content() or "").strip()
        if name in cell_text:
            return r
    return None


def _sort_cooperation_by_update_desc(page, on_progress: ProgressCb) -> None:
    """
    Click the 更新时间 sort trigger until the down-arrow indicator is active.
    byted has a 3-state cycle (neutral → asc → desc → neutral). Old code
    assumed neutral start and clicked twice, but the user's session may
    persist asc/desc state from earlier — leading us to land on asc by
    accident. Now we click up to 3 times and verify Down_active in DOM.
    """
    sort_header = page.locator(
        "th:has(span.byted-Table-HeadCellContentTitle:has-text('更新时间'))"
    ).first
    if sort_header.count() == 0:
        on_progress("WARN: 更新时间 sort header not found; skipping sort.")
        return
    button = sort_header.locator("button.byted-TableQueryTrigger")
    if button.count() == 0:
        on_progress("WARN: sort trigger button not found in 更新时间 header.")
        return

    for attempt in range(1, 4):
        if _is_sort_desc_active(sort_header):
            on_progress(f"Sorted cooperation by 更新时间 desc (after {attempt - 1} click).")
            return
        button.click()
        page.wait_for_timeout(600)
    on_progress("WARN: tried 3 sort clicks but could not verify desc state.")


def _is_sort_desc_active(sort_header) -> bool:
    """down-arrow icon gets class 'byted-TableQueryTrigger-Down_active' when desc."""
    down_active = sort_header.locator(".byted-TableQueryTrigger-Down_active")
    return down_active.count() > 0


def _read_cooperation_rows(page, limit: int) -> list[dict]:
    rows = page.locator("tr.byted-Table-Row").all()
    rows = [r for r in rows if r.locator("td.byted-Table-Cell").count() > 0]
    rows = rows[:limit]
    page_url = page.url or ""
    page_region = _parse_region(page_url)
    out: list[dict] = []
    for r in rows:
        cells = r.locator("td.byted-Table-Cell").all()
        first_text = (cells[0].text_content() or "").strip() if cells else ""
        # First cell layout: image + name + project_id button. Strip ID digits
        # out of the textual content to derive a clean project_name.
        m = _PROJECT_ID_RE.search(first_text)
        project_id = m.group(0) if m else ""
        project_name = _PROJECT_ID_RE.sub("", first_text).strip()
        update_time = (cells[7].text_content() or "").strip() if len(cells) > 7 else ""
        # Page URL's region applies to the whole tab in single-region installs
        # (the common case). Skip per-row anchor scan when the URL already has one.
        region = page_region or _extract_region_from_row(r)
        out.append({
            "project_name": project_name,
            "project_id": project_id,
            "update_time": update_time,
            "region": region,
        })
    return out


def _extract_region_from_row(row) -> str:
    """Walk anchor hrefs in the row, pull the first '?region=xxx' slug seen."""
    links = row.locator("a[href*='region=']").all()
    for link in links:
        href = link.get_attribute("href") or ""
        region = _parse_region(href)
        if region:
            return region
    return ""


def _parse_region(url: str) -> str:
    if not url:
        return ""
    m = _REGION_QUERY_RE.search(url)
    return m.group(1) if m else ""


def _open_drawer_and_capture(page, coop_idx: int) -> str:
    rows = page.locator("tr.byted-Table-Row").all()
    rows = [r for r in rows if r.locator("td.byted-Table-Cell").count() > 0]
    if coop_idx >= len(rows):
        raise AcceptError(f"cooperation row index {coop_idx} out of bounds")
    row = rows[coop_idx]
    row.click()
    page.wait_for_timeout(1500)
    # Cooperation tab has a side panel with "查看项目简介" button. Click it.
    detail_btn = page.locator("button:has-text('查看项目简介')").first
    if detail_btn.count() == 0:
        # Fallback: take whatever is on page after row click
        return page.content()
    detail_btn.click(timeout=5000)
    try:
        page.locator(".byted-drawer-dialog-show").first.wait_for(
            state="visible", timeout=5000
        )
    except Exception:
        pass
    try:
        page.locator(".byted-loading-block").first.wait_for(
            state="hidden", timeout=10000
        )
    except Exception:
        pass
    page.wait_for_timeout(400)
    html = page.content()
    # Close drawer for next iteration
    page.keyboard.press("Escape")
    try:
        page.locator(".byted-drawer-dialog-show").first.wait_for(
            state="hidden", timeout=3000
        )
    except Exception:
        pass
    return html


def _random_sleep(page, lo: float, hi: float) -> None:
    if hi <= 0:
        return
    secs = random.uniform(lo, hi)
    page.wait_for_timeout(int(secs * 1000))
