from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .. import paths
from ..config import require_str as _require_str
from .browser import headed_chromium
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

    with headed_chromium(user_data_dir, first_url, timeout_ms) as (_ctx, page):
        on_progress(f"Browser opened at {first_url}.")
        on_login_ready()

        for region_idx, (region_display, region_url) in enumerate(region_urls.items(), 1):
            region_slug = _parse_region_slug(region_url) or region_display
            on_progress(
                f"\n=== region {region_idx}/{len(region_urls)}: "
                f"{region_display} ({region_slug}) ==="
            )
            if region_idx > 1:
                # Login persists across regions in the same browser session.
                page.goto(region_url)
            on_progress(f"Current URL: {page.url}")

            try:
                page.wait_for_selector("tr.byted-Table-Row", timeout=15000)
            except Exception:
                snapshot_path = _save_debug_snapshot(
                    page, f"no-rows-{region_slug}"
                )
                on_progress(
                    f"Region {region_display}: no project rows within 15s. "
                    f"Saved HTML snapshot to {snapshot_path}. Skipping this region."
                )
                # Don't abort the whole scrape — other regions might still work.
                continue

            all_rows = page.locator("tr.byted-Table-Row").all()
            rows = [r for r in all_rows if r.locator("td.byted-Table-Cell").count() > 0]
            on_progress(
                f"  Region {region_display}: {len(all_rows)} total / "
                f"{len(rows)} data rows."
            )
            if limit is not None:
                rows = rows[:limit]
                on_progress(f"  Capped to first {len(rows)} for this region (--limit).")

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
                        f"  [{i}/{len(rows)}] OK {row_data.get('project_name', '?')} "
                        f"(labels: {len(labels)})"
                    )
                    _close_drawer(page)
                    page.wait_for_timeout(300)
                except Exception as exc:
                    row_data["_error"] = str(exc)
                    on_progress(f"  [{i}/{len(rows)}] FAIL {exc}")
                orders.append(row_data)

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
