from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)


FIELD_KEYS = [
    "project_name",
    "project_id",
    "invite_date",
    "country",
    "language",
    "brand",
    "description",
    "tiktok_category",
    "required_creators",
    "creator_category",
    "audience_gender",
    "project_url",
]


class ScrapeConfigError(Exception):
    pass


def _require_str(cfg: dict, *path: str) -> str:
    cur: object = cfg
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            raise ScrapeConfigError(
                f"runtime.yaml missing required setting: {'.'.join(path)}"
            )
        cur = cur[key]
    if not isinstance(cur, str) or cur.strip() == "":
        raise ScrapeConfigError(
            f"runtime.yaml setting {'.'.join(path)} is empty — fill it before running."
        )
    return cur


def _detail_selectors(cfg: dict) -> dict[str, str]:
    sel = (cfg.get("scrape") or {}).get("detail_selectors") or {}
    missing = [k for k in FIELD_KEYS if not (sel.get(k) or "").strip()]
    if missing:
        raise ScrapeConfigError(
            "runtime.yaml scrape.detail_selectors empty for: " + ", ".join(missing)
        )
    return {k: sel[k] for k in FIELD_KEYS}


def write_orders_json(
    orders: list[dict], out_dir: Path, run_id: str | None = None
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    rid = run_id or datetime.now().strftime("%Y-%m-%d-%H%M%S")
    final = out_dir / f"{rid}-orders.json"
    tmp = final.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(orders, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(final)
    return final


def collect_order_urls(page, list_selector: str, limit: int | None) -> list[str]:
    raise NotImplementedError(
        "Phase B: implement after user provides DOM selector for the project list."
    )


def fetch_order_detail(page, url: str, detail_selectors: dict[str, str]) -> dict:
    raise NotImplementedError(
        "Phase B: implement after user provides detail-page selectors."
    )


def _hold_browser_for_inspection() -> None:
    print(
        "\n>>> Browser stays open for DevTools inspection.\n"
        ">>> Fill the missing selectors in config/runtime.yaml, then close this\n"
        ">>> window (Ctrl+C) and re-run `uv run tiktok scrape --limit 1`."
    )
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n>>> Closing browser.")


def scrape_orders(cfg: dict, limit: int | None = None) -> Path | None:
    from playwright.sync_api import sync_playwright

    start_url = _require_str(cfg, "scrape", "start_url")
    user_data_dir = Path.cwd() / _require_str(cfg, "scrape", "user_data_dir")
    orders_dir = Path.cwd() / (
        (cfg.get("paths") or {}).get("orders_dir") or "data/orders"
    )
    timeout_ms = int((cfg.get("scrape") or {}).get("page_timeout_sec", 30)) * 1000

    user_data_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(user_data_dir),
            headless=False,
            viewport={"width": 1440, "height": 900},
        )
        ctx.set_default_timeout(timeout_ms)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(start_url)

        try:
            input(
                "\n>>> Confirm you are logged in and on the project list page.\n"
                ">>> Press Enter to continue (Ctrl+C to abort)... "
            )
        except (EOFError, KeyboardInterrupt):
            print("\n>>> Aborted before scraping.")
            ctx.close()
            return None

        list_selector = ((cfg.get("scrape") or {}).get("list_selector") or "").strip()
        if not list_selector:
            print("\n[INFO] scrape.list_selector is empty in runtime.yaml.")
            _hold_browser_for_inspection()
            ctx.close()
            return None

        try:
            detail_sel = _detail_selectors(cfg)
        except ScrapeConfigError as e:
            print(f"\n[INFO] {e}")
            _hold_browser_for_inspection()
            ctx.close()
            return None

        urls = collect_order_urls(page, list_selector, limit)
        log.info("collected %d order URLs", len(urls))

        orders: list[dict] = []
        for i, url in enumerate(urls, 1):
            try:
                data = fetch_order_detail(page, url, detail_sel)
                data["_source_url"] = url
                orders.append(data)
                print(f"  [{i}/{len(urls)}] OK  {url}")
            except Exception as exc:
                log.exception("failed to fetch %s", url)
                print(f"  [{i}/{len(urls)}] FAIL {url}: {exc}")

        ctx.close()

    return write_orders_json(orders, orders_dir)
