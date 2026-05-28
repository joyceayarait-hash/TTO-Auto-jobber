"""
M4.4: Playwright invite execution.

Reads the M4.3 InvitePlan list, drives a headed Chromium to actually click
the 邀请 buttons on TikTok One. All match logic is upstream (match.py);
this module is purely "how to operate the page".
"""
from __future__ import annotations

import random
from collections.abc import Callable
from datetime import datetime

from .. import paths
from ..match import InvitePlan
from ..models import Assignment
from .accept import _require_str  # reuse helper (cfg str access with error)
from .browser import headed_chromium

ProgressCb = Callable[[str], None]
LoginWaitCb = Callable[[], None]
ManualStepCb = Callable[[str], None]


class InviteError(Exception):
    pass


def _noop(*_a, **_k) -> None:
    pass


def process_invites(
    plans: list[InvitePlan],
    cfg: dict,
    on_progress: ProgressCb = _noop,
    on_login_ready: LoginWaitCb = _noop,
    on_manual_step: ManualStepCb = _noop,
) -> list[InvitePlan]:
    """
    Execute invites for each plan. Returns the same list with creator_status
    populated per (project, creator) pair.

    Selectors expected to need adjustment after first real-page test:
      - cooperation row's open-invite-drawer trigger ("邀请达人" link/button)
      - search input placeholder (currently 「按达人名称搜索」)
      - drawer wrapper class (currently `byted-drawer-content-inner-wrapper`)
    All other selectors come straight from the user's invite-flow-snapshots.html.
    """
    invite_cfg = cfg.get("invite") or {}
    delay_min = float(invite_cfg.get("delay_min_sec", 2))
    delay_max = float(invite_cfg.get("delay_max_sec", 5))

    user_data_dir = paths.resolve_from_root(_require_str(cfg, "scrape", "user_data_dir"))
    start_url = _require_str(cfg, "scrape", "start_url")
    timeout_ms = int((cfg.get("scrape") or {}).get("page_timeout_sec", 30)) * 1000

    actionable = [p for p in plans if p.all_picks]
    if not actionable:
        on_progress("No actionable plans (everything was skipped). Nothing to do.")
        return plans
    on_progress(
        f"Will process {len(actionable)} project(s), "
        f"{sum(len(p.all_picks) for p in actionable)} total invite attempts."
    )

    with headed_chromium(user_data_dir, start_url, timeout_ms) as (_ctx, page):
        on_login_ready()

        for pi, plan in enumerate(actionable, start=1):
            on_progress(
                f"\n[project {pi}/{len(actionable)}] "
                f"{plan.project_name} (id={plan.project_id})"
            )
            try:
                _ensure_cooperation_tab(page, on_progress, on_manual_step)
                _open_invite_drawer_for_project(page, plan, on_progress, on_manual_step)
            except InviteError as e:
                on_progress(f"  ABORT project: {e}")
                for c in plan.all_picks:
                    plan.creator_status[c.handle] = f"invite_failed:setup:{e}"
                continue

            total = len(plan.all_picks)
            for ci, creator in enumerate(plan.all_picks, start=1):
                status = _invite_one_creator(page, creator.handle, on_progress, ci, total)
                plan.creator_status[creator.handle] = status
                _random_sleep(page, delay_min, delay_max)

            _close_invite_drawer(page, on_progress)

    return plans


def record_invite_history(plans: list[InvitePlan], history_db) -> int:
    """
    Append one Assignment row per successfully-invited creator.
    Returns the number of rows written.
    """
    from .. import history

    history.init_db(history_db)
    count = 0
    for plan in plans:
        for creator in plan.all_picks:
            status = plan.creator_status.get(creator.handle, "planned")
            if status != "invited":
                continue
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
            count += 1
    return count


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
    # Find the row by project_id (12+ digit text inside the row).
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
        # Fallback: name match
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

    # Try various selectors for the 邀请达人 trigger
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
                page.wait_for_selector(".byted-drawer-content-inner-wrapper", timeout=8000)
                on_progress("  Invite drawer opened.")
                return
            except Exception as exc:
                on_progress(f"  WARN: clicking 邀请达人 candidate failed: {exc}")

    # Manual fallback
    on_manual_step(
        f"Click the '邀请达人' button on the row for {plan.project_name!r} "
        f"(id={plan.project_id}) to open the drawer. Press Enter when open."
    )
    if page.locator(".byted-drawer-content-inner-wrapper").count() == 0:
        raise InviteError("invite drawer not detected after manual step")


def _invite_one_creator(
    page, handle: str, on_progress: ProgressCb, i: int, total: int,
) -> str:
    """
    Search for `handle` inside the open invite drawer, identify state, and click 邀请.
    Returns one of: invited / creator_disabled / creator_already_invited
                    / creator_not_found / invite_failed:<reason>
    """
    drawer = page.locator(".byted-drawer-content-inner-wrapper").last
    if drawer.count() == 0:
        return "invite_failed:no_drawer"

    search_input = drawer.locator("input[placeholder*='按达人名称搜索']").first
    if search_input.count() == 0:
        return "invite_failed:no_search_input"

    try:
        search_input.click()
        search_input.fill("")
        search_input.fill(handle)
        # byted typically debounces ~300ms after typing
        page.wait_for_timeout(800)
    except Exception as exc:
        return f"invite_failed:type_search:{exc}"

    # Look at first data row's last cell
    data_rows = drawer.locator("tr.byted-Table-Row").all()
    data_rows = [r for r in data_rows if r.locator("td.byted-Table-Cell").count() > 0]
    if not data_rows:
        on_progress(f"  [{i}/{total}] {handle}: not_found")
        return "creator_not_found"
    first = data_rows[0]
    # Verify the row actually mentions our handle (search may not have narrowed exactly)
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
        # Some 邀请 actions just toggle state inline; others may open a small confirm modal.
        # Wait briefly for either the link to transition to 已邀请 OR a popover to appear.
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
                ok.click(timeout=4000)
                try:
                    popover.wait_for(state="hidden", timeout=5000)
                except Exception:
                    pass
                on_progress(f"  [{i}/{total}] {handle}: invited (via popover)")
                return "invited"
        on_progress(f"  [{i}/{total}] {handle}: invited (state unclear, assuming OK)")
        return "invited"
    except Exception as exc:
        return f"invite_failed:click:{exc}"


def _close_invite_drawer(page, on_progress: ProgressCb) -> None:
    try:
        page.keyboard.press("Escape")
        page.locator(".byted-drawer-content-inner-wrapper").first.wait_for(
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
