from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .. import paths
from ..config import require_str as _require_str
from .browser import browser_or_reuse
from .enrich import enrich_orders
from .extract import extract_from_html
from .regions import parse_region_slug as _parse_region_slug
from .regions import resolve_region_urls as _resolve_region_urls


class ScrapeError(Exception):
    pass


ProgressCb = Callable[[str], None]
LoginWaitCb = Callable[[], None]


_PENDING_ROW_CELL_KEYS = (
    "project_name",
    "brand",
    "solution_type",
    "required_creators",
    "time_remaining",
    "action",
)


def _noop(*_args, **_kwargs) -> None:
    pass


def write_orders_json(orders: list[dict], out_dir: Path, run_id: str | None = None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    rid = run_id or datetime.now().strftime("%Y-%m-%d-%H%M%S")
    final = out_dir / f"{rid}-pending.json"
    tmp = final.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(orders, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(final)
    return final


def _read_row_cells(row) -> dict[str, str]:
    cells = row.locator("td.byted-Table-Cell").all()
    out: dict[str, str] = {}
    for key, cell in zip(_PENDING_ROW_CELL_KEYS, cells, strict=False):
        text = (cell.text_content() or "").strip()
        if text:
            out[key] = text
    return out


def _save_debug_snapshot(page, label: str) -> Path:
    snap_dir = paths.data_path(".devtools-snapshots")
    snap_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    out = snap_dir / f"{ts}-{label}.html"
    try:
        html = page.content()
    except Exception as exc:
        html = f"<!-- could not capture page content: {exc} -->"
    out.write_text(html, encoding="utf-8")
    return out


# ---------- network-tolerance helpers ----------

def _wait_for_load_settled(page, on_progress: ProgressCb, timeout_ms: int = 20000) -> None:
    """
    Wait for the page to finish initial load + initial data XHRs.
    Falls back to a static sleep if networkidle never fires (some SPA
    pages keep polling / long-poll connections open).
    """
    try:
        page.wait_for_load_state("networkidle", timeout=timeout_ms)
    except Exception:
        on_progress(
            f"    (networkidle didn't fire within {timeout_ms // 1000}s; "
            "falling back to 3s sleep — page may keep polling)"
        )
        page.wait_for_timeout(3000)


def _detect_empty_state(page) -> bool:
    """
    Return True if the page shows a byted 'empty' state element (= no
    pending projects today in this region). Distinguishes legitimate
    '0 待回复' from 'still loading / network slow'.
    """
    try:
        empty = page.locator(".byted-Table-Empty, .byted-empty").first
        if empty.count() > 0 and empty.is_visible(timeout=500):
            return True
    except Exception:
        pass
    return False


def _wait_for_first_data_row(page, timeout_ms: int = 30000) -> bool:
    """
    Wait until at least ONE tr.byted-Table-Row has a real td.byted-Table-Cell
    child (= data row, not skeleton). Returns True if found, False on timeout.

    byted often renders empty <tr> skeletons before XHR data arrives —
    a plain wait_for_selector('tr.byted-Table-Row') would return early
    and we'd see 0 data rows.
    """
    try:
        page.wait_for_function(
            "() => { const rows = document.querySelectorAll('tr.byted-Table-Row'); "
            "for (const r of rows) { "
            "  if (r.querySelector('td.byted-Table-Cell')) return true; "
            "} return false; }",
            timeout=timeout_ms,
        )
        return True
    except Exception:
        return False


def _wait_for_row_count_stable(
    page, settle_seconds: float = 2.0, max_seconds: float = 10.0,
) -> int:
    """
    Poll tr.byted-Table-Row count every 500ms. Return when count hasn't
    changed for `settle_seconds`, or after `max_seconds` total. Returns
    the final count.

    Without this, reading rows mid-render can miss lazy-loaded ones at
    the bottom (last run: US showed 17 in browser but code saw 16).
    """
    deadline = time.time() + max_seconds
    last_count = page.locator("tr.byted-Table-Row").count()
    last_change = time.time()
    while time.time() < deadline:
        page.wait_for_timeout(500)
        cur = page.locator("tr.byted-Table-Row").count()
        if cur != last_count:
            last_count = cur
            last_change = time.time()
        elif time.time() - last_change >= settle_seconds:
            return cur
    return last_count


_DESCRIPTION_LOADED_JS = """
() => {
    const labels = document.querySelectorAll('div.text-gray-11.font-semibold');
    for (const lbl of labels) {
        const txt = (lbl.textContent || '').trim();
        if (txt === '项目描述' || txt === '项目名称') {
            const sib = lbl.nextElementSibling;
            if (sib && sib.classList.contains('text-gray-9')
                    && sib.classList.contains('mt-4')) {
                const val = (sib.textContent || '').trim();
                if (val && val !== '--') return true;
            }
        }
    }
    return false;
}
"""


def _wait_for_drawer_ready(page) -> None:
    """
    Wait for the byted drawer to open AND for its async content to actually
    render. The old "wait for loading-block hidden" approach was unreliable
    because some region tabs don't show a loading block — we'd capture while
    cells still read '--' placeholder, losing every label.

    Now: wait for the 项目描述 (or 项目名称) cell to hold non-placeholder text.
    Falls back to a 1.5s static wait if the smart wait times out (some
    projects legitimately have placeholder descriptions).
    """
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
    try:
        page.wait_for_function(_DESCRIPTION_LOADED_JS, timeout=4000)
    except Exception:
        # Legitimately-empty project, or DOM changed; just bear longer wait.
        page.wait_for_timeout(1500)


def _close_drawer(page) -> None:
    """Close the byted drawer: try Escape, fallback to clicking the close icon."""
    page.keyboard.press("Escape")
    try:
        page.locator(".byted-drawer-dialog-show").first.wait_for(
            state="hidden", timeout=3000
        )
        return
    except Exception:
        pass
    close_icon = page.locator(".byted-drawer-close-icon").first
    if close_icon.count() > 0:
        try:
            close_icon.click(timeout=2000, force=True)
            page.locator(".byted-drawer-dialog-show").first.wait_for(
                state="hidden", timeout=3000
            )
        except Exception:
            pass


def _capture_expanded_panel_html(page) -> str:
    """
    Expanded detail uses a byted-drawer (slides in from the right). We dump
    full page HTML and let extract_from_html filter the label-value pairs by
    class — robust against drawer wrapper changes.
    """
    return page.content()


def scrape_pending(
    cfg: dict,
    limit: int | None = None,
    on_progress: ProgressCb = _noop,
    on_login_ready: LoginWaitCb = _noop,
    skip_enrich: bool = False,
    external_page=None,
) -> Path:
    """
    Open headed Chromium, wait for user-confirmed login, then iterate rows on
    the pending tab, click-expand each, extract its label-value pairs, and
    write the result to data/orders/{ts}-pending.json.

    Pure business function: no print, no input, no CLI deps. Progress and
    login-wait flow through the supplied callbacks.
    """
    user_data_dir = paths.resolve_from_root(_require_str(cfg, "scrape", "user_data_dir"))
    orders_dir = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("orders_dir") or "data/orders"
    )
    timeout_ms = int((cfg.get("scrape") or {}).get("page_timeout_sec", 30)) * 1000
    region_urls = _resolve_region_urls(cfg)

    on_progress(f"Will scrape {len(region_urls)} region(s): {list(region_urls.keys())}")

    orders: list[dict] = []
    first_url = next(iter(region_urls.values()))

    with browser_or_reuse(
        external_page, user_data_dir, first_url, timeout_ms, on_login_ready
    ) as page:
        on_progress(f"Browser ready at {first_url}.")

        for region_idx, (region_display, region_url) in enumerate(region_urls.items(), 1):
            region_slug = _parse_region_slug(region_url) or region_display
            on_progress(
                f"\n=== region {region_idx}/{len(region_urls)}: "
                f"{region_display} ({region_slug}) ==="
            )
            if region_idx > 1:
                # Login persists across regions in the same browser session.
                page.goto(region_url)

            # Network-tolerance: wait for initial load + data XHRs to settle
            # before assuming "no rows". Slow networks need this.
            _wait_for_load_settled(page, on_progress, timeout_ms=20000)
            on_progress(f"Current URL: {page.url}")

            # Legitimate empty: byted shows .byted-Table-Empty / .byted-empty
            # element when 0 待回复. Skip cleanly, don't treat as error.
            if _detect_empty_state(page):
                on_progress(
                    f"  Region {region_display}: 0 待回复 today "
                    f"(empty-state element visible). Nothing to scrape."
                )
                continue

            # Wait for at least one ROW WITH DATA (not skeleton). 30s tolerates
            # slow networks. If still nothing, snapshot + skip just this region.
            if not _wait_for_first_data_row(page, timeout_ms=30000):
                snapshot_path = _save_debug_snapshot(
                    page, f"no-rows-{region_slug}"
                )
                on_progress(
                    f"Region {region_display}: no data rows within 30s. "
                    f"Saved HTML snapshot to {snapshot_path}. Skipping this region."
                )
                continue

            # Walk every page of 待回复 results, not just page 1.
            collected_in_region = 0
            page_idx = 1
            while True:
                # Wait for row count to stop changing (avoid lazy-render miss
                # like US 17→16). Returns stable count or last seen on timeout.
                stable_count = _wait_for_row_count_stable(
                    page, settle_seconds=2.0, max_seconds=10.0,
                )
                on_progress(
                    f"  Region {region_display} page {page_idx}: "
                    f"row count stabilized at {stable_count}."
                )

                all_rows = page.locator("tr.byted-Table-Row").all()
                rows = [r for r in all_rows if r.locator("td.byted-Table-Cell").count() > 0]
                on_progress(
                    f"  Region {region_display} page {page_idx}: "
                    f"{len(all_rows)} total / {len(rows)} data rows."
                )

                if limit is not None:
                    remaining = limit - collected_in_region
                    if remaining <= 0:
                        on_progress(
                            f"  Region {region_display}: --limit reached "
                            f"({collected_in_region}); stopping pagination."
                        )
                        break
                    if len(rows) > remaining:
                        rows = rows[:remaining]
                        on_progress(
                            f"  Capped to first {len(rows)} on this page (--limit)."
                        )

                for i, row in enumerate(rows, 1):
                    row_data: dict[str, object] = {
                        "_region_slug": region_slug,
                        "_region_display": region_display,
                    }
                    try:
                        row_data.update(_read_row_cells(row))
                        row.click()
                        _wait_for_drawer_ready(page)
                        panel_html = _capture_expanded_panel_html(page)
                        labels = extract_from_html(panel_html) if panel_html else {}
                        row_data["_labels"] = labels
                        on_progress(
                            f"  [p{page_idx} {i}/{len(rows)}] OK "
                            f"{row_data.get('project_name', '?')} "
                            f"(labels: {len(labels)})"
                        )
                        _close_drawer(page)
                        page.wait_for_timeout(300)
                    except Exception as exc:
                        row_data["_error"] = str(exc)
                        on_progress(f"  [p{page_idx} {i}/{len(rows)}] FAIL {exc}")
                    orders.append(row_data)
                    collected_in_region += 1

                # Try advancing to the next page; stop on disabled / no-pager
                if limit is not None and collected_in_region >= limit:
                    break
                if not _go_to_next_recon_page(page, on_progress):
                    on_progress(
                        f"  Region {region_display}: no more pages "
                        f"(processed {collected_in_region} order(s) across {page_idx} page(s))."
                    )
                    break
                page_idx += 1

        if _scrape_unraised_zero(orders, region_urls):
            raise ScrapeError(
                "Every region returned zero rows. Likely causes: not on the "
                "等待回复 sub-tab in any region, selector mismatch, or content "
                "in an iframe. Inspect data/.devtools-snapshots/ for the HTML."
            )

    if not skip_enrich:
        on_progress(f"\nEnriching {len(orders)} orders (translation + classify)...")
        enrich_orders(orders, cfg, on_progress=on_progress)

    out = write_orders_json(orders, orders_dir)
    on_progress(f"Wrote {out}")
    return out


def _scrape_unraised_zero(orders: list[dict], regions: dict[str, str]) -> bool:
    """If we attempted >=1 region but extracted 0 rows total, treat as error."""
    return len(regions) >= 1 and len(orders) == 0


_PAGER_ITEM_SEL = "li.byted-pager-item, li.ks-pager-item, .byted-pager-item, .ks-pager-item"
_PAGER_NEXT_ICON_SEL = ".byted-icon-right, .ks-icon-right"


def _go_to_next_recon_page(page, on_progress: ProgressCb) -> bool:
    """
    Click the recon table's pager 'next' button. Returns True if the page
    actually advanced (verified by first-row text change), False if there
    is no next page, the button is disabled, or rows didn't refresh.
    """
    # Snapshot first row text — used to detect actual page change after click
    first_cells = page.locator("tr.byted-Table-Row td.byted-Table-Cell").all()
    snapshot = ""
    if first_cells:
        try:
            snapshot = (first_cells[0].text_content() or "")[:120]
        except Exception:
            pass

    pager_items = page.locator(_PAGER_ITEM_SEL).all()
    if not pager_items:
        return False  # single-page table

    next_item = None
    for item in pager_items:
        if item.locator(_PAGER_NEXT_ICON_SEL).count() > 0:
            cls = item.get_attribute("class") or ""
            if "disabled" in cls.lower():
                return False
            next_item = item
            break
    if next_item is None:
        return False

    try:
        next_item.click(timeout=3000)
    except Exception as exc:
        on_progress(f"    pager next click failed: {exc}")
        return False

    # Wait for first row to change (= new page rendered) or timeout
    try:
        page.wait_for_function(
            "(snap) => { "
            "  const cells = document.querySelectorAll("
            "    'tr.byted-Table-Row td.byted-Table-Cell'); "
            "  if (cells.length === 0) return false; "
            "  return (cells[0].textContent || '').slice(0, 120) !== snap; "
            "}",
            arg=snapshot,
            timeout=10000,
        )
        page.wait_for_timeout(500)  # let lazy rows render
        return True
    except Exception:
        on_progress("    pager next clicked but rows didn't change in 10s — stopping")
        return False
