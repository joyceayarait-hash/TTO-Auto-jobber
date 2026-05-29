"""
M4.4: Playwright invite execution.

Reads the M4.3 InvitePlan list, drives a headed Chromium to actually click
the 邀请 buttons on TikTok One. All match logic is upstream (match.py);
this module is purely "how to operate the page".

Each successful invite is written to history immediately, so a mid-batch
crash doesn't cause duplicate invites on the next run.
"""
from __future__ import annotations

import random
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .. import history, paths
from ..config import require_str as _require_str
from ..match import InvitePlan
from ..models import Assignment
from .browser import headed_chromium
from .regions import slug_index

ProgressCb = Callable[[str], None]
LoginWaitCb = Callable[[], None]
ManualStepCb = Callable[[str], None]


class InviteError(Exception):
    pass


def _noop(*_a, **_k) -> None:
    pass


# "剩余名额 2/4" or "剩余名额: 2 / 4" — grab the first number (= remaining slots).
_REMAINING_QUOTA_RE = re.compile(r"剩余名额[\s:：]*(\d+)\s*/\s*(\d+)")


def process_invites(
    plans: list[InvitePlan],
    cfg: dict,
    history_db: Path,
    on_progress: ProgressCb = _noop,
    on_login_ready: LoginWaitCb = _noop,
    on_manual_step: ManualStepCb = _noop,
) -> list[InvitePlan]:
    """
    Multi-region browser flow:
      1. Group `plans` by region slug (from InvitePlan.region_slug).
      2. Open ONE browser session, wait for login once.
      3. For each region with actionable plans: navigate to that region URL,
         loop projects, open invite drawer, fire invites.

    Writes to history.assignments immediately after each successful invite, so
    a mid-batch crash does NOT leave already-sent invites unrecorded (which
    would cause duplicates on the next run).
    """
    invite_cfg = cfg.get("invite") or {}
    delay_min = float(invite_cfg.get("delay_min_sec", 2))
    delay_max = float(invite_cfg.get("delay_max_sec", 5))

    user_data_dir = paths.resolve_from_root(_require_str(cfg, "scrape", "user_data_dir"))
    timeout_ms = int((cfg.get("scrape") or {}).get("page_timeout_sec", 30)) * 1000

    history.init_db(history_db)

    slug_map = slug_index(cfg)
    if not slug_map:
        raise InviteError("no regions configured in runtime.yaml (scrape.regions / start_url)")
    grouped = _group_plans_by_region(plans, slug_map)
    actionable_grouped = [(d, u, s, [p for p in ps if p.all_picks])
                          for d, u, s, ps in grouped]
    actionable_grouped = [g for g in actionable_grouped if g[3]]

    if not actionable_grouped:
        on_progress("No actionable plans (everything was skipped). Nothing to do.")
        return plans
    on_progress(
        f"Will process {sum(len(g[3]) for g in actionable_grouped)} project(s) "
        f"across {len(actionable_grouped)} region(s), "
        f"{sum(len(p.all_picks) for g in actionable_grouped for p in g[3])} total invite attempts."
    )

    first_url = actionable_grouped[0][1]

    with headed_chromium(user_data_dir, first_url, timeout_ms) as (_ctx, page):
        on_login_ready()

        for region_idx, (display, url, slug, region_plans) in enumerate(
            actionable_grouped, start=1
        ):
            on_progress(
                f"\n=== region {region_idx}/{len(actionable_grouped)}: "
                f"{display} ({slug}) — {len(region_plans)} project(s) ==="
            )
            if region_idx > 1:
                page.goto(url)
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    page.wait_for_timeout(1500)

            _process_invites_one_region(
                page, region_plans, history_db,
                delay_min, delay_max,
                on_progress, on_manual_step,
            )

    return plans


def _process_invites_one_region(
    page,
    region_plans: list[InvitePlan],
    history_db: Path,
    delay_min: float,
    delay_max: float,
    on_progress: ProgressCb,
    on_manual_step: ManualStepCb,
) -> None:
    """Run invite flow for a single region (page is already on that region URL)."""
    for pi, plan in enumerate(region_plans, start=1):
        on_progress(
            f"\n  [project {pi}/{len(region_plans)}] "
            f"{plan.project_name} (id={plan.project_id})"
        )
        try:
            _ensure_cooperation_tab(page, on_progress, on_manual_step)
            _open_invite_drawer_for_project(page, plan, on_progress, on_manual_step)
        except InviteError as e:
            on_progress(f"    ABORT project: {e}")
            for c in plan.all_picks:
                plan.creator_status[c.handle] = f"invite_failed:setup:{e}"
            continue

        # Cap by live drawer quota — authoritative beats history math.
        live_remaining = _read_live_remaining_quota(page)
        picks = plan.all_picks
        if live_remaining is not None and live_remaining < len(picks):
            on_progress(
                f"    LIVE quota check: drawer shows {live_remaining} slots remaining "
                f"(plan had {len(picks)}); capping."
            )
            for excess in picks[live_remaining:]:
                plan.creator_status[excess.handle] = "skipped:quota_exhausted"
            picks = picks[:live_remaining]

        for ci, creator in enumerate(picks, start=1):
            status = _invite_one_creator(page, creator.handle, on_progress, ci, len(picks))
            plan.creator_status[creator.handle] = status
            if status == "invited":
                _record_one_invite(history_db, plan, creator)
            _random_sleep(page, delay_min, delay_max)

        _close_invite_drawer(page, on_progress)


def _group_plans_by_region(
    plans: list[InvitePlan],
    slug_map: dict[str, tuple[str, str]],
) -> list[tuple[str, str, str, list[InvitePlan]]]:
    """
    Group plans by region_slug. Plans with missing/unknown slug fall back to
    the first configured region (back-compat for collection xlsx from before
    multi-region).

    Returns list of (display, url, slug, [plans]) in slug_map iteration order.
    """
    if not slug_map:
        return []
    fallback_slug = next(iter(slug_map.keys()))
    by_slug: dict[str, list[InvitePlan]] = {}
    for p in plans:
        slug = (p.region_slug or "").strip().lower()
        if slug not in slug_map:
            slug = fallback_slug
        by_slug.setdefault(slug, []).append(p)
    return [
        (display, url, slug, by_slug.get(slug, []))
        for slug, (display, url) in slug_map.items()
    ]


def _record_one_invite(history_db: Path, plan: InvitePlan, creator) -> None:
    """Write a single 'invited' assignment row. Idempotent enough for our use."""
    history.record_assignment(
        history_db,
        Assignment(
            project_name=plan.project_name,
            project_id=plan.project_id,
            creator_id=creator.user_id,
            accepted_at=datetime.now(),
            status="invited",
        ),
    )


# ---------- internal: page operations ----------

def _ensure_cooperation_tab(page, on_progress: ProgressCb, on_manual_step: ManualStepCb) -> None:
    """Click the 合作 tab if not already active; ask user to do it manually as fallback."""
    tab_loaded = False
    try:
        page.locator(".byted-tab-bar-item").first.wait_for(state="visible", timeout=8000)
        tab_loaded = True
    except Exception:
        pass
    if tab_loaded:
        tab = page.locator(".byted-tab-bar-item").filter(has_text="合作").first
        if tab.count() > 0:
            cls = tab.get_attribute("class") or ""
            if "byted-tab-bar-item-active" not in cls:
                try:
                    tab.click(timeout=5000)
                    page.wait_for_timeout(800)
                    on_progress("  Switched to 合作 tab.")
                    return
                except Exception as exc:
                    on_progress(f"  WARN: click 合作 tab failed: {exc}")
            else:
                return
    on_manual_step("Click the '合作' tab in the browser, then press Enter to continue.")


def _open_invite_drawer_for_project(
    page, plan: InvitePlan, on_progress: ProgressCb, on_manual_step: ManualStepCb,
) -> None:
    """
    Find the cooperation row for plan.project_id and click its 邀请达人 trigger.

    The exact trigger selector is unverified — invite-flow-snapshots.html captured
    the drawer AFTER opening. Heuristic order:
      1. Look for a button or link with text 「邀请达人」 inside the project's row
      2. Fall back to asking the user to click it manually
    """
    rows = page.locator("tr.byted-Table-Row").all()
    rows = [r for r in rows if r.locator("td.byted-Table-Cell").count() > 0]
    target_row = None
    for r in rows:
        first_cell = r.locator("td.byted-Table-Cell").first
        text = (first_cell.text_content() or "")
        if plan.project_id and plan.project_id in text:
            target_row = r
            break
    if target_row is None:
        for r in rows:
            first_cell = r.locator("td.byted-Table-Cell").first
            text = (first_cell.text_content() or "")
            if plan.project_name and plan.project_name in text:
                target_row = r
                break
    if target_row is None:
        raise InviteError(
            f"could not locate row for project {plan.project_id or plan.project_name!r}"
        )

    candidates = [
        target_row.locator("button:has-text('邀请达人')"),
        target_row.locator("a:has-text('邀请达人')"),
        target_row.locator("ks-link-1-1-1b:has-text('邀请达人')"),
        target_row.locator(":text('邀请达人')"),
    ]
    for cand in candidates:
        if cand.count() > 0:
            try:
                cand.first.click(timeout=5000)
                page.wait_for_selector(".byted-drawer-dialog-show", timeout=8000)
                on_progress("  Invite drawer opened.")
                return
            except Exception as exc:
                on_progress(f"  WARN: clicking 邀请达人 candidate failed: {exc}")

    on_manual_step(
        f"Click the '邀请达人' button on the row for {plan.project_name!r} "
        f"(id={plan.project_id}) to open the drawer. Press Enter when open."
    )
    if page.locator(".byted-drawer-dialog-show").count() == 0:
        raise InviteError("invite drawer not detected after manual step")


def _read_live_remaining_quota(page) -> int | None:
    """
    Scrape '剩余名额 X/Y' from the open drawer's header. Returns X (int) or
    None if not parseable — caller treats None as 'don't cap, trust the plan'.
    """
    drawer = page.locator(".byted-drawer-dialog-show").last
    if drawer.count() == 0:
        return None
    try:
        text = drawer.text_content(timeout=2000) or ""
    except Exception:
        return None
    m = _REMAINING_QUOTA_RE.search(text)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _invite_one_creator(
    page, handle: str, on_progress: ProgressCb, i: int, total: int,
) -> str:
    """
    Search for `handle` inside the open invite drawer, identify state, and click 邀请.
    Returns one of:
      invited / creator_disabled / creator_already_invited / creator_not_found
      / invite_failed:<reason>
    """
    drawer = page.locator(".byted-drawer-dialog-show").last
    if drawer.count() == 0:
        return "invite_failed:no_drawer"

    search_input = drawer.locator("input[placeholder*='按达人名称搜索']").first
    if search_input.count() == 0:
        return "invite_failed:no_search_input"

    try:
        # Clear with a settled gap before refilling — byted debounces input ~300ms
        # and two rapid fill() calls can race, leaving the page on the stale search.
        search_input.fill("")
        page.wait_for_timeout(400)
        search_input.fill(handle)
        page.wait_for_timeout(800)
    except Exception as exc:
        return f"invite_failed:type_search:{exc}"

    data_rows = drawer.locator("tr.byted-Table-Row").all()
    data_rows = [r for r in data_rows if r.locator("td.byted-Table-Cell").count() > 0]
    if not data_rows:
        on_progress(f"  [{i}/{total}] {handle}: not_found")
        return "creator_not_found"
    first = data_rows[0]
    row_text = (first.text_content() or "").lower()
    if handle.lower() not in row_text:
        on_progress(f"  [{i}/{total}] {handle}: not_found (search returned unrelated row)")
        return "creator_not_found"

    action_cell = first.locator("td.byted-Table-Cell").last
    invited_link = action_cell.locator("ks-link-1-1-1b:has-text('已邀请')")
    invite_link = action_cell.locator("ks-link-1-1-1b:has-text('邀请')").first
    if invited_link.count() > 0:
        on_progress(f"  [{i}/{total}] {handle}: already_invited")
        return "creator_already_invited"
    if invite_link.count() == 0:
        on_progress(f"  [{i}/{total}] {handle}: no_action_link_found")
        return "invite_failed:no_action_link"

    aria = invite_link.get_attribute("aria-disabled") or ""
    if aria.lower() == "true":
        on_progress(f"  [{i}/{total}] {handle}: disabled")
        return "creator_disabled"

    try:
        invite_link.click(timeout=5000)
    except Exception as exc:
        return f"invite_failed:click:{exc}"

    # Detect success / popover-confirm / error toast.
    try:
        action_cell.locator("ks-link-1-1-1b:has-text('已邀请')").wait_for(
            state="visible", timeout=4000,
        )
        on_progress(f"  [{i}/{total}] {handle}: invited")
        return "invited"
    except Exception:
        pass

    # Confirmation popover path
    popover = page.locator(".byted-popover.byted-popover-show").last
    if popover.count() > 0:
        ok = popover.locator("button.byted-confirm-ok")
        if ok.count() > 0:
            try:
                ok.click(timeout=4000)
                try:
                    popover.wait_for(state="hidden", timeout=5000)
                except Exception:
                    pass
                on_progress(f"  [{i}/{total}] {handle}: invited (via popover)")
                return "invited"
            except Exception as exc:
                return f"invite_failed:popover:{exc}"

    # Last check: did an error toast appear?
    toast_text = _read_error_toast(page)
    if toast_text:
        on_progress(f"  [{i}/{total}] {handle}: FAIL toast={toast_text!r}")
        return f"invite_failed:toast:{toast_text}"

    on_progress(f"  [{i}/{total}] {handle}: invited (state unclear, assuming OK)")
    return "invited"


def _read_error_toast(page) -> str:
    """Best-effort: read any visible byted error/warning toast text."""
    selectors = (
        ".byted-toast-error",
        ".byted-toast-warning",
        ".byted-message-error",
        ".byted-message-warning",
        ".byted-toast.byted-toast-show",
    )
    for sel in selectors:
        loc = page.locator(sel).last
        if loc.count() > 0:
            try:
                if loc.is_visible(timeout=200):
                    txt = (loc.text_content(timeout=500) or "").strip()
                    if txt:
                        return txt[:200]
            except Exception:
                continue
    return ""


def _close_invite_drawer(page, on_progress: ProgressCb) -> None:
    try:
        page.keyboard.press("Escape")
        page.locator(".byted-drawer-dialog-show").first.wait_for(
            state="hidden", timeout=4000,
        )
        on_progress("  Drawer closed.")
    except Exception:
        on_progress("  WARN: drawer close may have failed (Escape didn't dismiss).")


def _random_sleep(page, lo: float, hi: float) -> None:
    if hi <= 0:
        return
    secs = random.uniform(lo, hi)
    page.wait_for_timeout(int(secs * 1000))
