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
from .browser import browser_or_reuse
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
    external_page=None,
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

    with browser_or_reuse(
        external_page, user_data_dir, first_url, timeout_ms, on_login_ready
    ) as page:
        on_progress(f"Browser ready at {first_url}.")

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

    # Layer 1a: exact name match on heuristic-filtered candidates
    accepted_names = [r.reviewed.project_name for r in accepted]
    exact_pairings = cooperation.match_exact(accepted_names, candidates)
    matched_count = sum(1 for v in exact_pairings.values() if v is not None)
    on_progress(f"  Exact-name match (filtered): {matched_count}/{len(accepted)}.")

    # Layer 1b: for targets still unmatched, fall back to FULL scanned rows.
    # The heuristic filter targets "fresh accepts with 0 invites", but the
    # user accepted these projects so we want them regardless — they may
    # just have existing invites or be older listings of same project.
    unmatched_after_1a = [ai for ai, ci in exact_pairings.items() if ci is None]
    if unmatched_after_1a and all_coop and all_coop is not candidates:
        used_pids = {
            candidates[ci].get("project_id")
            for ci in exact_pairings.values()
            if ci is not None
        }
        recovered = 0
        for ai in unmatched_after_1a:
            name = accepted_names[ai].strip()
            for coop_row in all_coop:
                if coop_row.get("project_id") in used_pids:
                    continue
                if coop_row.get("project_name", "").strip() == name:
                    candidates.append(coop_row)
                    exact_pairings[ai] = len(candidates) - 1
                    used_pids.add(coop_row.get("project_id"))
                    recovered += 1
                    on_progress(
                        f"    fallback matched {name!r} in full scan "
                        f"(heuristic excluded — likely has existing invites)"
                    )
                    break
        if recovered:
            on_progress(f"  Exact-name match (full-scan fallback): +{recovered}.")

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
                    "time_remaining": str(ro.raw.get("剩余时间") or ""),
                })
            ai_pairings = cooperation.match_with_ai(
                ai_input, remaining_candidates, provider, on_progress, cost_log,
                debug_dump_dir=paths.data_path(".devtools-snapshots"),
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
    matched_for_url: list[tuple[int, dict]] = []  # filled by loop below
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
        matched_for_url.append((ai, coop))

    # Capture REAL detail-page URLs — independently per project.
    #
    # Each project does its OWN cooperation reset + walk-pages-by-name +
    # click + capture. Slower (~10s per project = ~2.5min for 14) but
    # bulletproof: per-project failures don't propagate; cooperation tab
    # state shifts between scan and capture (other users updating projects)
    # don't matter because we search by NAME (stable) not by page_index.
    if matched_for_url:
        on_progress(
            f"  Capturing real URLs for {len(matched_for_url)} project(s) "
            f"(one independent navigation per project)…"
        )
        cooperation_url = _strip_pagination_params(page.url)
        url_ok = 0
        for ai, _coop in matched_for_url:
            result = accepted[ai]
            name = result.reviewed.project_name
            url = _harvest_one_project_url(
                page,
                project_name=name,
                cooperation_url=cooperation_url,
                on_progress=on_progress,
            )
            result.project_url = url
            if url:
                url_ok += 1
            short_url = url if len(url) < 90 else url[:87] + "..."
            on_progress(
                f"    URL {name!r} -> "
                + (short_url if url else "(not found; M5 falls back to template)")
            )
        on_progress(
            f"  URL capture summary: {url_ok}/{len(matched_for_url)} succeeded."
        )


def _strip_pagination_params(url: str) -> str:
    """Drop ?page=/?pageSize= from URL if present, keep region + filter."""
    if not url:
        return url
    # Simple strip — keep base url + region + filter, drop other params
    base, _, query = url.partition("?")
    if not query:
        return url
    kept = []
    for kv in query.split("&"):
        k = kv.split("=", 1)[0].lower()
        if k in ("region", "filter"):
            kept.append(kv)
    return base + ("?" + "&".join(kept) if kept else "")


def _harvest_one_project_url(
    page,
    project_name: str,
    cooperation_url: str,
    on_progress: ProgressCb,
    max_pages: int = 10,
) -> str:
    """
    Fresh, independent capture for ONE project:
      1. page.goto(cooperation_url) + switch to 合作 tab + sort DESC
      2. Walk pages 1..max_pages looking for project_name (by row text)
      3. Click row → wait URL change → return page.url

    NO state shared with previous/next iterations. Slow but bulletproof:
    every failure is local, doesn't cascade.

    Search uses project NAME (stable across cooperation refresh), not
    project_id from scan. Page positions can shift between scan and now
    (other users updating projects) — name is the reliable anchor.
    """
    if not project_name or not project_name.strip():
        return ""

    # Step 1: fresh navigation + tab + sort
    try:
        page.goto(cooperation_url, timeout=10000)
        page.wait_for_load_state("domcontentloaded", timeout=8000)
    except Exception as e:
        on_progress(f"    goto cooperation failed: {e}")
        return ""
    if not _click_tab(page, "合作", lambda _m: None):
        on_progress("    couldn't switch to '合作' tab")
        return ""
    try:
        page.wait_for_selector("tr.byted-Table-Row td.byted-Table-Cell", timeout=8000)
    except Exception:
        on_progress("    cooperation table didn't render after tab switch")
        return ""
    _sort_cooperation_by_update_desc(page, lambda _m: None)
    page.wait_for_timeout(1200)

    # Step 2: walk pages looking for the name
    for page_num in range(1, max_pages + 1):
        # Give rows time to populate (especially lazy bottom rows)
        try:
            page.wait_for_function(
                "() => document.querySelectorAll("
                "'tr.byted-Table-Row td.byted-Table-Cell').length >= 5",
                timeout=4000,
            )
        except Exception:
            pass
        page.wait_for_timeout(1000)

        target = page.locator("tr.byted-Table-Row", has_text=project_name).first
        try:
            target.wait_for(state="attached", timeout=3000)
        except Exception:
            target = None

        if target is not None and target.count() > 0:
            # Step 3: click the row, capture URL
            pre_url = page.url
            click_candidates = [
                target.locator("p.byted-typography").first,
                target.locator("td.byted-Table-Cell").first,
                target,
            ]
            for cand in click_candidates:
                try:
                    if cand.count() == 0:
                        continue
                    cand.click(timeout=3000)
                except Exception:
                    continue
                try:
                    page.wait_for_function(
                        "(prev) => location.href !== prev && "
                        "location.href.includes('/campaigns/')",
                        arg=pre_url, timeout=5000,
                    )
                    return page.url
                except Exception:
                    continue
            on_progress(
                f"    found {project_name!r} on page {page_num} but click "
                f"didn't trigger navigation"
            )
            return ""

        # Not on this page — paginate forward
        if not cooperation._click_next_page(page, lambda _m: None):
            on_progress(
                f"    {project_name!r} not found within {page_num} pages "
                f"(no more pages)"
            )
            return ""
        # Wait for pager to advance — verified by checked-item label
        try:
            page.wait_for_function(
                "(p) => { const a = document.querySelectorAll("
                "'li.byted-pager-item-checked'); "
                "return a.length > 0 && a[0].textContent.trim() === p; }",
                arg=str(page_num + 1),
                timeout=8000,
            )
        except Exception:
            on_progress(
                f"    pager didn't advance past page {page_num} for "
                f"{project_name!r}"
            )
            return ""

    on_progress(f"    {project_name!r} not found in first {max_pages} pages")
    return ""


def _capture_urls_single_pass_DEPRECATED(
    page,
    cooperation_url: str,
    target_pids: set[str],
    on_progress: ProgressCb,
    max_pages: int = 10,
) -> dict[str, str]:
    """
    Walk cooperation pages ONCE, opportunistically capturing real detail-page
    URLs for each target project_id via Ctrl+Click → new tab. Returns
    {project_id: url} for every target we found and captured.

    Why one pass: cooperation tab stays put throughout, so no re-sort and no
    re-paginate are ever needed. Each target captured in ~1 second via the
    new-tab open/close cycle.

    Strategy per target row encountered:
      1. Ctrl+Click → expect new tab popup → read URL → close → keep going.
      2. If no popup (TikTok ignored modifier): fall through to legacy
         per-project regular click + go_back, with state-loss tolerance.
    """
    captures: dict[str, str] = {}
    if not target_pids:
        return captures

    # Reset to cooperation page 1 + DESC sort to start scan from known state
    try:
        page.goto(cooperation_url, timeout=10000)
        page.wait_for_load_state("domcontentloaded", timeout=8000)
    except Exception as e:
        on_progress(f"    goto cooperation failed: {e}")
        return captures
    if not _click_tab(page, "合作", lambda _m: None):
        on_progress("    couldn't switch to '合作' tab")
        return captures
    try:
        page.wait_for_selector("tr.byted-Table-Row td.byted-Table-Cell", timeout=8000)
    except Exception:
        on_progress("    cooperation table didn't render")
        return captures
    _sort_cooperation_by_update_desc(page, lambda _m: None)
    page.wait_for_timeout(800)

    pending = set(target_pids)
    for page_idx in range(1, max_pages + 1):
        # Give all rows on this page time to render (especially lazy bottom rows)
        try:
            page.wait_for_function(
                "() => document.querySelectorAll("
                "'tr.byted-Table-Row td.byted-Table-Cell').length >= 5",
                timeout=5000,
            )
        except Exception:
            pass
        page.wait_for_timeout(800)

        # Find which targets are on this page (read all visible row pids)
        visible_pids = _read_visible_project_ids(page)
        targets_here = [pid for pid in pending if pid in visible_pids]
        on_progress(
            f"    page {page_idx}: {len(visible_pids)} rows visible, "
            f"{len(targets_here)} targets here"
        )

        for pid in targets_here:
            url = _capture_one_via_new_tab(page, pid, on_progress)
            if url:
                captures[pid] = url
                pending.discard(pid)

        if not pending:
            on_progress(f"    all {len(captures)} URLs captured by page {page_idx}; stopping.")
            break

        # Paginate to next page
        if not cooperation._click_next_page(page, lambda _m: None):
            on_progress(f"    no more pages after page {page_idx}; {len(pending)} URLs missing.")
            break
        # Wait for pager to actually advance (page content changes async)
        expected_label = str(page_idx + 1)
        try:
            page.wait_for_function(
                "(p) => { const a = document.querySelectorAll("
                "'li.byted-pager-item-checked'); "
                "return a.length > 0 && a[0].textContent.trim() === p; }",
                arg=expected_label,
                timeout=8000,
            )
        except Exception:
            on_progress(f"    pager didn't advance to {expected_label} in 8s; stopping.")
            break

    return captures


def _read_visible_project_ids(page) -> set[str]:
    """Pull project_id from the first cell of every visible row."""
    out: set[str] = set()
    import re as _re
    pat = _re.compile(r"(?<!\d)\d{12,20}(?!\d)")
    rows = page.locator("tr.byted-Table-Row").all()
    for r in rows:
        if r.locator("td.byted-Table-Cell").count() == 0:
            continue
        text = (r.locator("td.byted-Table-Cell").first.text_content() or "")
        m = pat.search(text)
        if m:
            out.add(m.group(0))
    return out


def _capture_one_via_new_tab(page, project_id: str, on_progress: ProgressCb) -> str:
    """
    Ctrl+Click the row containing project_id. If TikTok opens a new tab,
    read its URL and close it (cooperation tab state preserved).

    If TikTok ignores the modifier and treats it as a regular click,
    current tab navigates → we read URL → go_back → cooperation state
    likely lost; caller's outer pagination loop will retry whatever's
    still pending from page 1.
    """
    target = page.locator("tr.byted-Table-Row", has_text=project_id).first
    if target.count() == 0:
        return ""
    pre_url = page.url
    pre_page_count = len(page.context.pages)
    click_candidates = [
        target.locator("p.byted-typography").first,
        target.locator("td.byted-Table-Cell").first,
        target,
    ]
    for cand in click_candidates:
        try:
            if cand.count() == 0:
                continue
            try:
                with page.context.expect_page(timeout=2500) as new_page_info:
                    cand.click(modifiers=["ControlOrMeta"], timeout=3000)
                new_page = new_page_info.value
                try:
                    new_page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass
                url = new_page.url
                try:
                    new_page.close()
                except Exception:
                    pass
                return url
            except Exception:
                # No new tab opened. Two possibilities:
                # (a) Ctrl+Click was ignored, click did nothing — try next cand
                # (b) Ctrl+Click was treated as regular click → current tab
                #     navigated. Detect that and capture URL anyway.
                if page.url != pre_url and "/campaigns/" in page.url:
                    url = page.url
                    try:
                        page.go_back(timeout=3000)
                        page.wait_for_selector(
                            "tr.byted-Table-Row td.byted-Table-Cell", timeout=5000,
                        )
                    except Exception:
                        pass
                    return url
                # Also if a tab was opened but no popup event fired
                if len(page.context.pages) > pre_page_count:
                    extra = page.context.pages[-1]
                    url = extra.url
                    try:
                        extra.close()
                    except Exception:
                        pass
                    return url
                continue
        except Exception:
            continue
    on_progress(f"    Ctrl+Click yielded no URL for {project_id}")
    return ""


def _capture_real_url_for_project_DEPRECATED(
    page,
    project_id: str,
    cooperation_url: str,
    target_page_idx: int,
    on_progress: ProgressCb,
) -> str:
    """
    Capture the REAL detail-page URL for one project:
      1. page.goto(cooperation_url) — clean state
      2. re-sort by 更新时间 desc (state may not persist across goto)
      3. paginate to target_page_idx
      4. click row containing project_id → wait for URL change → return page.url

    Returns the captured URL or '' if any step failed.

    Slower than go_back but reliable: TikTok cooperation pagination is XHR
    (no URL change), so go_back always returns to page 1, breaking lookups
    for projects on page 2+.
    """
    if not project_id:
        return ""
    # ORDER MATTERS:
    #   1. page.goto — lands on default tab (邀请). If 邀请 has 0 待回复 rows
    #      (e.g. all already processed today), waiting for a data row HERE
    #      times out and we never reach the tab switch.
    #   2. Click 合作 tab (XHR — URL unchanged but content swaps).
    #   3. NOW wait for cooperation rows — 合作 always has projects.
    try:
        page.goto(cooperation_url, timeout=10000)
        page.wait_for_load_state("domcontentloaded", timeout=8000)
    except Exception as e:
        on_progress(f"    could not goto cooperation URL: {e}")
        return ""

    # Switch to 合作 tab BEFORE waiting for any table content
    if not _click_tab(page, "合作", lambda _m: None):
        on_progress(f"    couldn't switch to '合作' tab for {project_id}")
        return ""
    try:
        page.wait_for_selector(
            "tr.byted-Table-Row td.byted-Table-Cell", timeout=8000,
        )
    except Exception as e:
        on_progress(f"    cooperation table didn't render: {e}")
        return ""
    page.wait_for_timeout(500)

    # Re-sort to DESC (sort state doesn't persist across goto)
    _sort_cooperation_by_update_desc(page, lambda _m: None)
    page.wait_for_timeout(800)

    # Paginate forward to target page
    for step in range(max(0, target_page_idx - 1)):
        if not cooperation._click_next_page(page, lambda _m: None):
            on_progress(
                f"    paginate stopped at page {step + 1}, "
                f"target was page {target_page_idx}"
            )
            return ""
        # CRITICAL: verify pagination actually took effect server-side.
        # _click_next_page returns True after clicking, but TikTok's XHR
        # row fetch may not have started — we need to wait for the pager's
        # "checked" indicator to advance to the new page number. Without
        # this, we proceed too fast and the row search runs against stale
        # page-N rows (still in DOM mid-transition).
        expected_page_label = str(step + 2)  # started at page 1, want page step+2
        try:
            page.wait_for_function(
                "(p) => { const a = document.querySelectorAll("
                "'li.byted-pager-item-checked'); "
                "return a.length > 0 && a[0].textContent.trim() === p; }",
                arg=expected_page_label,
                timeout=6000,
            )
        except Exception:
            on_progress(
                f"    pager didn't advance to page {expected_page_label} in 6s"
            )
            return ""
        # Wait for the new page's row XHR data to fully populate the table.
        # networkidle is more accurate than a fixed timeout — covers slow
        # cell-data fetches that lag a few seconds.
        try:
            page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        page.wait_for_timeout(500)

    # Locate project row on current page — wait_for handles lazy-rendered
    # rows at the bottom of the page (byted renders rows top-to-bottom; an
    # immediate count() check misses rows still en-route to DOM).
    #
    # If not found on expected page, walk forward up to 3 more pages: the
    # cooperation tab can shift between scan and URL-capture (other users
    # / projects updating) — what was on page 2 during scan might be on
    # page 3 now. Keeps US's race-on-page-2 from being a hard failure.
    target = page.locator("tr.byted-Table-Row", has_text=project_id).first
    found = False
    try:
        target.wait_for(state="attached", timeout=5000)
        found = True
    except Exception:
        pass
    if not found:
        for _extra_step in range(3):
            if not cooperation._click_next_page(page, lambda _m: None):
                break
            try:
                page.wait_for_function(
                    "() => document.querySelectorAll("
                    "'tr.byted-Table-Row td.byted-Table-Cell').length >= 5",
                    timeout=4000,
                )
            except Exception:
                pass
            page.wait_for_timeout(600)
            target = page.locator(
                "tr.byted-Table-Row", has_text=project_id
            ).first
            try:
                target.wait_for(state="attached", timeout=3000)
                on_progress(
                    f"    project {project_id} found on adjacent page "
                    f"(scan said page {target_page_idx})"
                )
                found = True
                break
            except Exception:
                continue
    if not found:
        on_progress(
            f"    project {project_id} not found on page {target_page_idx} "
            f"or 3 adjacent pages"
        )
        return ""

    pre_url = page.url
    candidates = [
        target.locator("p.byted-typography").first,
        target.locator("td.byted-Table-Cell").first,
        target,  # whole row
    ]
    for cand in candidates:
        try:
            if cand.count() == 0:
                continue
            cand.click(timeout=3000)
        except Exception:
            continue
        try:
            page.wait_for_function(
                "(prev) => location.href !== prev && location.href.includes('/campaigns/')",
                arg=pre_url, timeout=4000,
            )
            return page.url
        except Exception:
            continue
    on_progress(
        f"    could not navigate to project {project_id}; clicks didn't trigger nav"
    )
    return ""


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
