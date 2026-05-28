from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .. import paths
from ..config import ConfigError
from .browser import headed_chromium
from .enrich import enrich_orders
from .extract import extract_from_html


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


def _require_str(cfg: dict, *path: str) -> str:
    cur: object = cfg
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            raise ConfigError(f"runtime.yaml missing required setting: {'.'.join(path)}")
        cur = cur[key]
    if not isinstance(cur, str) or not cur.strip():
        raise ConfigError(
            f"runtime.yaml setting {'.'.join(path)} is empty — fill it before running."
        )
    return cur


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


def _wait_for_drawer_ready(page) -> None:
    """Best-effort: wait for the byted drawer to open and content to finish loading."""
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
    page.wait_for_timeout(300)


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
    start_url = _require_str(cfg, "scrape", "start_url")
    user_data_dir = paths.resolve_from_root(_require_str(cfg, "scrape", "user_data_dir"))
    orders_dir = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("orders_dir") or "data/orders"
    )
    timeout_ms = int((cfg.get("scrape") or {}).get("page_timeout_sec", 30)) * 1000

    orders: list[dict] = []

    with headed_chromium(user_data_dir, start_url, timeout_ms) as (_ctx, page):
        on_progress(f"Browser opened at {start_url}.")
        on_login_ready()

        on_progress(f"Current URL: {page.url}")
        on_progress(f"Page title: {page.title()}")
        on_progress(f"Frames in page: {len(page.frames)}")
        for fr in page.frames:
            on_progress(f"  - frame: {fr.url[:120]}")

        try:
            page.wait_for_selector("tr.byted-Table-Row", timeout=15000)
        except Exception as exc:
            snapshot_path = _save_debug_snapshot(page, "no-rows")
            on_progress(
                f"Could not find tr.byted-Table-Row within 15s. "
                f"Saved page HTML to {snapshot_path} for inspection."
            )
            raise ScrapeError(
                "No project rows found. Possible causes: not on the 等待回复 tab, "
                "wrong selector, or content is inside an iframe. "
                f"Page HTML snapshot: {snapshot_path}"
            ) from exc

        on_progress("Login confirmed. Collecting rows...")
        all_rows = page.locator("tr.byted-Table-Row").all()
        # Skip header rows (header has <th>, data rows have <td.byted-Table-Cell>).
        rows = [r for r in all_rows if r.locator("td.byted-Table-Cell").count() > 0]
        on_progress(
            f"Total tr.byted-Table-Row matches: {len(all_rows)}; "
            f"data rows after header filter: {len(rows)}."
        )
        if limit is not None:
            rows = rows[:limit]
        on_progress(f"Will process {len(rows)} rows.")

        for i, row in enumerate(rows, 1):
            row_data: dict[str, object] = {}
            try:
                row_data = dict(_read_row_cells(row))
                row.click()
                _wait_for_drawer_ready(page)
                panel_html = _capture_expanded_panel_html(page)
                labels = extract_from_html(panel_html) if panel_html else {}
                row_data["_labels"] = labels
                on_progress(
                    f"[{i}/{len(rows)}] OK {row_data.get('project_name', '?')} "
                    f"(labels: {len(labels)})"
                )
                _close_drawer(page)
                page.wait_for_timeout(300)
            except Exception as exc:
                row_data["_error"] = str(exc)
                on_progress(f"[{i}/{len(rows)}] FAIL {exc}")
            orders.append(row_data)

    if not skip_enrich:
        on_progress("Enriching with translation + AI classify...")
        enrich_orders(orders, cfg, on_progress=on_progress)

    out = write_orders_json(orders, orders_dir)
    on_progress(f"Wrote {out}")
    return out
