"""Background worker thread for running business pipelines from the GUI.

G.2c: full pipeline orchestration — scrape → review (inline GUI table) →
process → invite. Fill is excluded from auto-pipeline because it needs a
tracking xlsx path; it stays a button-triggered op on the Tracking page.

Architecture:
- Main thread runs PyWebView event loop.
- Each workflow run spawns a fresh worker `threading.Thread`.
- sync_playwright is created/used on that thread (single-thread ownership).
- Progress + state pushed to JS via `window.evaluate_js("window.bus.emit(...)")`.
- Blocking modals (login, manual-step, review) use `threading.Event`:
  worker emits `workflow:show-*`, waits on Event;
  JS calls `api.confirm_*` / `api.submit_review` which sets the Event;
  worker unblocks and continues.
"""
from __future__ import annotations

import json
import threading
import traceback
from datetime import datetime
from typing import Any

_window = None

# single-run-at-a-time state
_worker_thread: threading.Thread | None = None
_login_event: threading.Event | None = None
_manual_event: threading.Event | None = None
_review_event: threading.Event | None = None
_review_payload: dict[str, Any] = {}
_cancel_event: threading.Event | None = None


def bind_window(window) -> None:
    global _window
    _window = window


def emit(event: str, data: Any = None) -> None:
    if _window is None:
        return
    try:
        payload = json.dumps(data if data is not None else {}, ensure_ascii=False, default=str)
        js = f"window.bus && window.bus.emit({json.dumps(event)}, {payload})"
        _window.evaluate_js(js)
    except Exception:
        pass


def _log(tag: str, line: str, level: str = "info") -> None:
    """Shorthand for the very common workflow:log emit."""
    emit("workflow:log", {"tag": tag, "line": line, "level": level})


# ---------- public bridge surface --------------------------------------------

def start_scrape() -> dict:
    return _start_thread(_run_scrape, name="scrape")


def start_full_pipeline() -> dict:
    return _start_thread(_run_full_pipeline, name="full")


def confirm_login() -> dict:
    if _login_event is not None:
        _login_event.set()
    return {"ok": True}


def confirm_manual() -> dict:
    if _manual_event is not None:
        _manual_event.set()
    return {"ok": True}


def submit_review(decisions: list[str]) -> dict:
    """JS calls api.submit_review(decisions) where decisions is a list of
    'accept' | 'reject' | 'skip' indexed by review row position."""
    global _review_payload
    _review_payload = {"decisions": list(decisions or [])}
    if _review_event is not None:
        _review_event.set()
    return {"ok": True, "count": len(decisions or [])}


def cancel_run() -> dict:
    if _cancel_event is not None:
        _cancel_event.set()
    # also unblock any pending modal so the worker can exit cleanly
    for ev in (_login_event, _manual_event, _review_event):
        if ev is not None:
            ev.set()
    return {"cancelled": True}


def is_running() -> bool:
    return _worker_thread is not None and _worker_thread.is_alive()


def _cancelled() -> bool:
    """True if the user requested cancel. Checked at stage boundaries so a
    cancel during one stage stops the next from starting (mid-stage abort
    would need cancel plumbed into the Playwright loops — separate feature)."""
    return _cancel_event is not None and _cancel_event.is_set()


def _start_thread(target, name: str) -> dict:
    global _worker_thread, _cancel_event
    if _worker_thread is not None and _worker_thread.is_alive():
        return {"started": False, "reason": "already running"}
    _cancel_event = threading.Event()
    _worker_thread = threading.Thread(target=target, name=f"workflow-{name}", daemon=True)
    _worker_thread.start()
    return {"started": True}


# ---------- callback adapters ------------------------------------------------

def _progress_factory(default_tag: str):
    def cb(msg: str) -> None:
        line = str(msg).rstrip("\n")
        tag = _detect_tag(line) or default_tag
        emit("workflow:log", {"tag": tag, "line": line, "level": _detect_level(line)})
    return cb


def _noop(*_a, **_k) -> None:
    """No-op callback — used when the worker owns login/browser itself
    and the per-stage on_login_ready should do nothing."""


def _on_login_ready() -> None:
    global _login_event
    _login_event = threading.Event()
    emit("workflow:show-login", {})
    _log("login", "Waiting for you to log in...", "info")
    _login_event.wait()
    _login_event = None
    _log("login", "Login confirmed.", "ok")


def _on_manual_step(message: str) -> None:
    global _manual_event
    _manual_event = threading.Event()
    emit("workflow:show-manual", {"text": str(message)})
    _log("manual", f"Waiting: {message}", "warn")
    _manual_event.wait()
    _manual_event = None
    _log("manual", "Manual step confirmed.", "ok")


# ---------- pipeline stages --------------------------------------------------

def _run_scrape() -> None:
    """Single-stage: just scrape. Kept for testing isolation."""
    from tiktok_auto import config
    from tiktok_auto.scrape import scrape_pending

    started_at = datetime.now()
    try:
        emit("workflow:started", {"ts": started_at.isoformat(timespec="seconds")})
        emit("workflow:stage", {"stage": "scrape", "status": "running"})
        cfg = config.load_runtime_config()
        scrape_pending(
            cfg,
            on_progress=_progress_factory("scrape"),
            on_login_ready=_on_login_ready,
        )
        elapsed = (datetime.now() - started_at).total_seconds()
        emit("workflow:stage", {"stage": "scrape", "status": "done"})
        emit("workflow:done", {"stage": "scrape", "duration_sec": round(elapsed, 1)})
    except Exception as exc:
        emit("workflow:stage", {"stage": "scrape", "status": "failed"})
        emit("workflow:failed", {
            "stage": "scrape", "error": str(exc), "traceback": traceback.format_exc(),
        })


def _run_full_pipeline() -> None:
    """Full pipeline: scrape → review (inline UI) → process → invite.
    Fill is skipped (it's a separate op needing tracking xlsx selection)."""
    global _review_event, _review_payload
    from tiktok_auto import config, history, io_excel
    from tiktok_auto import paths as auto_paths
    from tiktok_auto.models import Assignment, ReviewedOrder
    from tiktok_auto.scrape import process_decisions, scrape_pending
    from tiktok_auto.scrape.browser import headed_chromium

    started_at = datetime.now()
    browser = None
    try:
        emit("workflow:started", {"ts": started_at.isoformat(timespec="seconds")})
        cfg = config.load_runtime_config()
        progress = _progress_factory

        # ----- ONE browser for the WHOLE pipeline -------------------------
        # Open it once, log in once; every stage (scrape/process/invite)
        # reuses this same page via external_page=. Avoids the browser
        # opening/closing 3 times and re-prompting login each stage.
        scrape_cfg = cfg.get("scrape") or {}
        user_data_dir = auto_paths.resolve_from_root(scrape_cfg["user_data_dir"])
        timeout_ms = int(scrape_cfg.get("page_timeout_sec", 30)) * 1000
        start_url = (
            scrape_cfg.get("start_url")
            or next(iter((scrape_cfg.get("regions") or {}).values()), "about:blank")
        )
        browser = headed_chromium(user_data_dir, start_url, timeout_ms)
        _ctx, page = browser.__enter__()
        _on_login_ready()   # single login confirmation for the entire run

        # ----- STAGE 1: SCRAPE ----------------------------------------------
        emit("workflow:stage", {"stage": "scrape", "status": "running"})
        orders_path = scrape_pending(
            cfg,
            on_progress=progress("scrape"),
            on_login_ready=_noop,
            external_page=page,
        )
        with open(orders_path, encoding="utf-8") as f:
            orders = json.load(f)
        emit("workflow:stage", {"stage": "scrape", "status": "done"})
        _log("scrape", f"Wrote {orders_path.name} · {len(orders)} orders", "ok")

        # structured summary for the ① scrape stage panel + status bar
        by_region: dict[str, int] = {}
        for o in orders:
            region = str(o.get("_region_display") or o.get("_region_slug") or "?")
            by_region[region] = by_region.get(region, 0) + 1
        emit("scrape:summary", {"total": len(orders), "by_region": by_region})

        if _cancelled():
            _log("run", "Cancelled after scrape.", "warn")
            return

        if not orders:
            _log("run", "No orders today. Pipeline complete.", "info")
            elapsed = round((datetime.now() - started_at).total_seconds(), 1)
            emit("workflow:done", {"stage": "full", "duration_sec": elapsed})
            return

        # ----- STAGE 2: REVIEW (GUI-inline) ---------------------------------
        emit("workflow:stage", {"stage": "review", "status": "running"})
        history_db = auto_paths.resolve_from_root(
            (cfg.get("paths") or {}).get("history_db") or "data/history.sqlite"
        )

        # Brand grades (G.2d): load once; missing file → empty dict → all NEW
        from tiktok_auto.brand_grades import load_brand_grades
        brand_grades_path = auto_paths.resolve_from_root(
            (cfg.get("paths") or {}).get("brand_grades") or "data/brand-grades.xlsx"
        )
        brand_grade_lookup = load_brand_grades(
            brand_grades_path, on_progress=progress("grades"),
        )

        review_rows = [
            io_excel._order_to_review_row(o, history_db, brand_grade_lookup)
            for o in orders
        ]

        _review_event = threading.Event()
        _review_payload = {}
        emit("workflow:show-review", {"rows": review_rows, "count": len(review_rows)})
        _log("review", f"{len(review_rows)} orders awaiting Y/N...", "info")
        _review_event.wait()
        decisions: list[str] = _review_payload.get("decisions") or []
        _review_event = None
        if _cancelled():
            _log("run", "Cancelled at review.", "warn")
            return

        # build ReviewedOrder objects, preserving region + labels for process.
        # CRITICAL: raw must be the FULL review-row dict (same shape as a CLI
        # review-xlsx record) — collection writing pulls 名额/AI 类型/国家/语言/
        # 描述 from raw.get(...). A minimal raw silently blanks those columns,
        # which then zeroes invite quotas (quota = 名额 - already_invited).
        reviewed: list[ReviewedOrder] = []
        labels_by_name: dict[str, dict] = {}
        for i, order in enumerate(orders):
            decision = (decisions[i] if i < len(decisions) else "skip") or "skip"
            if decision not in ("accept", "reject", "skip"):
                decision = "skip"
            pname = io_excel._resolve_project_name(order)
            brand = io_excel._resolve_brand(order)
            raw = dict(review_rows[i])  # full review row incl. 名额/region/etc
            reviewed.append(ReviewedOrder(
                project_name=pname, brand=brand, decision=decision, notes="", raw=raw,
            ))
            labels_by_name[pname] = (order.get("_labels") or {})

        n_acc = sum(1 for r in reviewed if r.decision == "accept")
        n_rej = sum(1 for r in reviewed if r.decision == "reject")
        emit("workflow:stage", {"stage": "review", "status": "done"})
        n_skip = len(reviewed) - n_acc - n_rej
        _log("review", f"Decisions: {n_acc} accept / {n_rej} reject / {n_skip} skip", "ok")

        if n_acc == 0 and n_rej == 0:
            _log("run", "Nothing to process (no accepts/rejects). Stopping.", "info")
            elapsed = round((datetime.now() - started_at).total_seconds(), 1)
            emit("workflow:done", {"stage": "full", "duration_sec": elapsed})
            return

        # ----- STAGE 3: PROCESS --------------------------------------------
        emit("workflow:stage", {"stage": "process", "status": "running"})
        results = process_decisions(
            reviewed, cfg,
            on_progress=progress("process"),
            on_login_ready=_noop,
            on_manual_step=_on_manual_step,
            labels_by_name=labels_by_name,
            external_page=page,
        )

        # write collection xlsx + history
        accepted_results = [
            r for r in results if r.status in ("accepted", "matched", "matched_no_detail")
        ]
        accepted_dir = auto_paths.resolve_from_root(
            (cfg.get("paths") or {}).get("accepted_dir") or "data/accepted"
        )
        month_xlsx = accepted_dir / f"{datetime.now().strftime('%Y-%m')}-accepted.xlsx"
        if accepted_results:
            io_excel.append_to_collection(accepted_results, month_xlsx)
        history.init_db(history_db)
        for r in results:
            if r.accepted_at is None:
                continue
            history.record_assignment(history_db, Assignment(
                project_name=r.reviewed.project_name,
                accepted_at=r.accepted_at,
                status=r.status,
                project_id=r.project_id,
            ))
        emit("workflow:stage", {"stage": "process", "status": "done"})
        _log("process", f"Accepted: {len(accepted_results)}. Collection: {month_xlsx.name}", "ok")

        # structured summary for the ③ process stage panel
        status_counts: dict[str, int] = {}
        for r in results:
            status_counts[r.status] = status_counts.get(r.status, 0) + 1
        emit("process:summary", {
            "counts": status_counts,
            "accepted": [
                {"name": r.reviewed.project_name,
                 "brand": r.reviewed.brand,
                 "project_id": r.project_id or ""}
                for r in accepted_results
            ],
            "collection": month_xlsx.name,
        })

        # ----- STAGE 4: INVITE ---------------------------------------------
        if _cancelled():
            _log("run", "Cancelled before invite (accepts already saved).", "warn")
        elif not accepted_results:
            _log("invite", "No accepts today — skipping invite.", "info")
        else:
            try:
                _invite_stage(cfg, history_db, external_page=page)
            except Exception as inv_exc:
                emit("workflow:stage", {"stage": "invite", "status": "failed"})
                _log("invite", f"Invite stage failed: {inv_exc}", "fail")
                _log("invite", traceback.format_exc(), "fail")
                # do not propagate — process already succeeded

        # ----- DONE --------------------------------------------------------
        elapsed = round((datetime.now() - started_at).total_seconds(), 1)
        _log("run", f"Pipeline complete in {elapsed}s. Fill tracking from the Tracking page.", "ok")
        emit("workflow:done", {"stage": "full", "duration_sec": elapsed})
    except Exception as exc:
        emit("workflow:failed", {
            "stage": "full", "error": str(exc), "traceback": traceback.format_exc(),
        })
    finally:
        # close the single pipeline browser (no-op if it never opened)
        if browser is not None:
            try:
                browser.__exit__(None, None, None)
            except Exception:
                pass


def _invite_stage(cfg: dict, history_db, external_page=None) -> None:
    """Shared INVITE stage. Used by the full pipeline AND the invite-only
    entry. Reads today's accepted projects from the month collection xlsx,
    builds plans against the creator pool, runs Playwright invites.

    external_page: when called from the full pipeline, the already-open
    pipeline browser is passed in for reuse; when None (invite-only entry),
    process_invites opens its own browser."""
    from tiktok_auto import paths as auto_paths
    from tiktok_auto.match import build_today_plans, load_creator_pool
    from tiktok_auto.scrape import process_invites

    progress = _progress_factory
    emit("workflow:stage", {"stage": "invite", "status": "running"})

    creators_xlsx = auto_paths.resolve_from_root(
        (cfg.get("paths") or {}).get("creators_db") or "data/creators.xlsx"
    )
    invite_cfg = cfg.get("invite") or {}
    sheet_to_country = invite_cfg.get("creator_sheets") or {}
    pool = load_creator_pool(
        creators_xlsx, sheet_to_country, on_progress=progress("invite"),
    )

    accepted_dir = auto_paths.resolve_from_root(
        (cfg.get("paths") or {}).get("accepted_dir") or "data/accepted"
    )
    month_xlsx = accepted_dir / f"{datetime.now().strftime('%Y-%m')}-accepted.xlsx"

    import pandas as pd
    if month_xlsx.exists():
        df = pd.read_excel(month_xlsx, sheet_name="accepted")
        collection_rows = df.to_dict("records")
    else:
        collection_rows = []
    _log("invite", f"Collection: {month_xlsx.name} · {len(collection_rows)} row(s) total")

    plans = build_today_plans(
        collection_rows, pool, history_db, invite_cfg,
        on_progress=progress("invite"),
    )
    _log("invite", f"Today's plans: {len(plans)} project(s)")

    if any(p.all_picks or p.quota_remaining > 0 for p in plans):
        process_invites(
            plans, cfg, history_db,
            on_progress=progress("invite"),
            on_login_ready=_noop if external_page is not None else _on_login_ready,
            on_manual_step=_on_manual_step,
            external_page=external_page,
        )
        counts: dict[str, int] = {}
        for p in plans:
            for s in p.creator_status.values():
                counts[s] = counts.get(s, 0) + 1
        summary = ", ".join(f"{k}={v}" for k, v in counts.items())
        _log("invite", f"Status: {summary}", "ok")
    else:
        counts = {}
        _log("invite", "No actionable plans (no projects accepted today, "
                       "or all quotas already filled).", "info")

    # structured summary for the ④ invite stage panel
    emit("invite:summary", {
        "counts": counts,
        "projects": [
            {
                "name": p.project_name,
                "quota": p.quota_remaining,
                "invited": sum(
                    1 for s in p.creator_status.values()
                    if s == "invited" or s.startswith("invited:")
                ),
                "skipped_reason": p.skipped_reason,
            }
            for p in plans
        ],
    })
    emit("workflow:stage", {"stage": "invite", "status": "done"})


def start_invite_only() -> dict:
    """Run ONLY the invite stage for today's already-accepted projects.
    Lets the user resume after a pipeline interruption without re-scraping."""
    return _start_thread(_run_invite_only, name="invite")


def _run_invite_only() -> None:
    from tiktok_auto import config
    from tiktok_auto import paths as auto_paths

    started_at = datetime.now()
    try:
        emit("workflow:started", {"ts": started_at.isoformat(timespec="seconds")})
        _log("run", "── invite-only run (today's accepted projects) ──")
        cfg = config.load_runtime_config()
        history_db = auto_paths.resolve_from_root(
            (cfg.get("paths") or {}).get("history_db") or "data/history.sqlite"
        )
        _invite_stage(cfg, history_db)
        elapsed = round((datetime.now() - started_at).total_seconds(), 1)
        emit("workflow:done", {"stage": "invite", "duration_sec": elapsed})
    except Exception as exc:
        emit("workflow:stage", {"stage": "invite", "status": "failed"})
        emit("workflow:failed", {
            "stage": "invite", "error": str(exc), "traceback": traceback.format_exc(),
        })


# ---------- helpers ----------------------------------------------------------

def _detect_tag(line: str) -> str:
    if line.startswith("[") and "]" in line[:24]:
        return line[1:line.index("]")]
    return ""


def _detect_level(line: str) -> str:
    upper = line.upper()
    if " FAIL" in upper or "ERROR" in upper or "ABORT" in upper:
        return "fail"
    if "WARN" in upper:
        return "warn"
    if " OK " in line or line.startswith("OK ") or " captured" in line or " stabilized" in line:
        return "ok"
    return "info"
