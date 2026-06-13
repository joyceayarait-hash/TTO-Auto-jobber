"""
M4: Auto-invite creators on TikTok One.

REWRITE 2: per-project flow uses captured project_url for direct navigation
instead of paginating cooperation tab. Three-tier creator invitation:
  1. plan.preferred  — creators matched by tag (from creators.xlsx)
  2. plan.fallback   — same pool, any tag (when preferred runs out)
  3. random fallback — 所有合作的达人 sub-tab on TikTok (when our pool
                       exhausted and project quota still not filled)

Each successful invite written to history immediately so a mid-batch crash
does NOT cause duplicate invites on the next run.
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
from .browser import browser_or_reuse

ProgressCb = Callable[[str], None]
LoginWaitCb = Callable[[], None]
ManualStepCb = Callable[[str], None]


class InviteError(Exception):
    pass


def _noop(*_a, **_k) -> None:
    pass


# Parses "剩余名额 X/Y" from drawer header
_REMAINING_QUOTA_RE = re.compile(r"剩余名额[\s:：]*(\d+)\s*/\s*(\d+)")


def process_invites(
    plans: list[InvitePlan],
    cfg: dict,
    history_db: Path,
    on_progress: ProgressCb = _noop,
    on_login_ready: LoginWaitCb = _noop,
    on_manual_step: ManualStepCb = _noop,
    external_page=None,
) -> list[InvitePlan]:
    """
    For each plan: open the project detail page via plan.project_url, click
    邀请达人 to open the drawer, then invite creators (pool → all-creators
    fallback). Each successful invite written to history immediately.
    """
    invite_cfg = cfg.get("invite") or {}
    delay_min = float(invite_cfg.get("delay_min_sec", 2))
    delay_max = float(invite_cfg.get("delay_max_sec", 5))
    enable_random_fallback = bool(invite_cfg.get("random_fallback_enabled", True))

    user_data_dir = paths.resolve_from_root(_require_str(cfg, "scrape", "user_data_dir"))
    start_url = _require_str(cfg, "scrape", "start_url")
    timeout_ms = int((cfg.get("scrape") or {}).get("page_timeout_sec", 30)) * 1000

    history.init_db(history_db)

    actionable = [p for p in plans if p.all_picks or p.quota_remaining > 0]
    if not actionable:
        on_progress("No actionable plans. Nothing to do.")
        return plans

    on_progress(
        f"Will process {len(actionable)} project(s), "
        f"{sum(len(p.all_picks) for p in actionable)} pool-invite attempts "
        f"(+ random fallback if quota not filled)."
    )

    with browser_or_reuse(
        external_page, user_data_dir, start_url, timeout_ms, on_login_ready
    ) as page:

        for pi, plan in enumerate(actionable, start=1):
            on_progress(
                f"\n=== project {pi}/{len(actionable)}: "
                f"{plan.project_name} (id={plan.project_id}) ==="
            )
            try:
                _invite_one_project(
                    page, plan, history_db,
                    delay_min, delay_max, enable_random_fallback,
                    on_progress, on_manual_step,
                )
            except Exception as e:
                on_progress(f"  ABORT project: {e}")
                for c in plan.all_picks:
                    if c.handle not in plan.creator_status:
                        plan.creator_status[c.handle] = f"invite_failed:project_abort:{e}"

    return plans


def _invite_one_project(
    page,
    plan: InvitePlan,
    history_db: Path,
    delay_min: float,
    delay_max: float,
    enable_random_fallback: bool,
    on_progress: ProgressCb,
    on_manual_step: ManualStepCb,
) -> None:
    """One project: navigate to detail page → open drawer → invite pool + random fallback."""
    if not plan.project_url:
        on_progress(
            "  SKIP: no project_url captured (re-run process or recover-cooperation first)"
        )
        for c in plan.all_picks:
            plan.creator_status[c.handle] = "skipped:no_project_url"
        return

    # Step 1: navigate to project detail page using the captured URL
    if not _navigate_to_project_detail(page, plan.project_url, on_progress):
        for c in plan.all_picks:
            plan.creator_status[c.handle] = "invite_failed:navigation"
        return

    # Step 2: click 邀请达人 button on detail page → opens drawer
    if not _open_invite_drawer_on_detail(page, on_progress, on_manual_step, plan):
        for c in plan.all_picks:
            plan.creator_status[c.handle] = "invite_failed:open_drawer"
        return

    # Step 3: live quota from drawer header
    live_remaining = _read_live_remaining_quota(page)
    quota = live_remaining if live_remaining is not None else len(plan.all_picks)
    on_progress(f"  Live quota: {quota} slot(s) remaining for this project.")

    # Step 4: invite from pool (preferred + fallback) up to quota
    invited_count = 0
    for ci, creator in enumerate(plan.all_picks, start=1):
        if invited_count >= quota:
            plan.creator_status[creator.handle] = "skipped:quota_exhausted"
            continue
        status = _invite_one_creator_in_drawer(
            page, creator.handle, on_progress, ci, len(plan.all_picks),
        )
        plan.creator_status[creator.handle] = status
        if status == "invited":
            _record_one_invite(history_db, plan, creator.user_id, creator.handle)
            invited_count += 1
        _random_sleep(page, delay_min, delay_max)

    # Step 5: random fallback from 所有合作的达人 when quota not filled
    if enable_random_fallback and invited_count < quota:
        remaining = quota - invited_count
        on_progress(
            f"  Pool exhausted; {remaining} slot(s) still open. "
            f"Falling back to 所有合作的达人 tab…"
        )
        extra = _fill_quota_from_all_creators(
            page, remaining, plan, history_db, delay_min, delay_max, on_progress,
        )
        invited_count += extra
        on_progress(
            f"  Random fallback added {extra} invite(s); "
            f"total this project: {invited_count}/{quota}."
        )


def _navigate_to_project_detail(page, project_url: str, on_progress: ProgressCb) -> bool:
    """page.goto the project URL + wait for detail page to render."""
    try:
        page.goto(project_url, timeout=20000)
        page.wait_for_load_state("domcontentloaded", timeout=10000)
    except Exception as e:
        on_progress(f"  ABORT: navigation failed: {e}")
        return False
    # SPA needs network-idle for project data + action bar to render.
    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:
        pass
    page.wait_for_timeout(800)
    return True


def _open_invite_drawer_on_detail(
    page, on_progress: ProgressCb, on_manual_step: ManualStepCb, plan: InvitePlan,
) -> bool:
    """
    On the project detail page, click 邀请达人 button (top-right).
    Drawer opens (.byted-drawer-dialog-show).

    Strategy (most → least specific):
      1. Wait for '邀请达人' text to appear in DOM (up to 12s — SPA late render)
      2. Try several locator strategies, click first hit
      3. If a dropdown menu appears (邀请达人 ▼ trigger) instead of drawer,
         click its first menu item
      4. On total failure, dump page HTML to .devtools-snapshots/ for debugging
         AND fall back to manual click prompt
    """
    # Wait for the text to appear ANYWHERE on the page (handles SPA late render).
    try:
        page.wait_for_function(
            "() => (document.body.innerText || '').includes('邀请达人')",
            timeout=12000,
        )
    except Exception:
        on_progress("  WARN: '邀请达人' text never appeared on page within 12s")

    invite_rx = re.compile(r"^\s*邀请达人")

    # NOTE: TikTok's "邀请达人" is a <ks-dropdown-button-1-1-1b> web component.
    # The visible text is in a child <p>, but the click handler lives on the
    # custom-element host. Click strategies targeting the inner <p> dispatch
    # the event on the wrong node → no action. Strategies below prefer the
    # host element first.
    strategies: list[tuple[str, Callable[[], object]]] = [
        ("ks-dropdown-button has-text",
         lambda: page.locator("ks-dropdown-button-1-1-1b:has-text('邀请达人')")),
        ("class=KsDropdownButton has-text",
         lambda: page.locator(".KsDropdownButton:has-text('邀请达人')")),
        ("ks-link/ks-button has-text",
         lambda: page.locator(
             "ks-link-1-1-1b:has-text('邀请达人'), ks-button:has-text('邀请达人')")),
        ("role=button name~=邀请达人",
         lambda: page.get_by_role("button", name=invite_rx)),
        ("button:has-text",
         lambda: page.locator("button:has-text('邀请达人')")),
        ("[role='button'] has-text",
         lambda: page.locator("[role='button']:has-text('邀请达人')")),
        ("text=邀请达人 (last resort)",
         lambda: page.locator("text=邀请达人")),
    ]

    # Rich console strips [bracket] as style tags. Use parens in log output.
    for name, get_loc in strategies:
        try:
            loc = get_loc()
            n = loc.count()
            if n == 0:
                continue
            target = loc.first
            target.wait_for(state="visible", timeout=2000)
            try:
                target.scroll_into_view_if_needed(timeout=1500)
            except Exception:
                pass
            try:
                target.click(timeout=3000)
            except Exception:
                target.click(timeout=3000, force=True)
            on_progress(f"  Clicked 邀请达人 via ({name}) — {n} match(es)")
        except Exception:
            continue

        page.wait_for_timeout(700)

        # Click on 邀请达人 button ALWAYS opens a dropdown menu first.
        # Then we click "合作的达人数" item in that menu to open the drawer.
        if _click_invite_menu_item_if_any(page, on_progress):
            try:
                page.wait_for_selector(".byted-drawer-dialog-show", timeout=5000)
                on_progress("  Invite drawer opened.")
                _select_all_collaborated_filter(page, on_progress)
                return True
            except Exception:
                pass

        # Some builds may open the drawer directly (no menu). Check.
        if page.locator(".byted-drawer-dialog-show").count() > 0:
            on_progress("  Invite drawer opened (direct).")
            _select_all_collaborated_filter(page, on_progress)
            return True

        # Drawer might still be loading — wait a touch more
        try:
            page.wait_for_selector(".byted-drawer-dialog-show", timeout=3000)
            on_progress("  Invite drawer opened (delayed).")
            _select_all_collaborated_filter(page, on_progress)
            return True
        except Exception:
            pass
        # That strategy clicked but drawer never opened — try next strategy

    # All strategies failed: dump page HTML for offline debugging
    _dump_detail_page_for_debug(page, plan, on_progress)

    on_progress("  WARN: 邀请达人 auto-click failed; falling back to manual step")
    on_manual_step(
        f"Click '邀请达人' on the project page for {plan.project_name!r}, then '合作的达人数' "
        f"in the dropdown, then '所有合作的达人'. Press Enter when search bar is visible."
    )
    return page.locator(".byted-drawer-dialog-show").count() > 0


def _select_all_collaborated_filter(page, on_progress: ProgressCb) -> bool:
    """
    Inside the open invite drawer, click the '所有合作的达人' radio button.
    This reveals the search bar + creator table. The radio may already be
    selected (byted-radio-checked) — in that case the click is a no-op.

    HTML pattern (byted radio):
      <label class="byted-radio ... byted-radio-checked">
        <input type="radio" />
        <span class="byted-radio-label">所有合作的达人</span>
      </label>
    """
    drawer = page.locator(".byted-drawer-dialog-show").last
    if drawer.count() == 0:
        return False

    # Wait briefly for radio group to render
    try:
        drawer.locator("label.byted-radio").first.wait_for(state="visible", timeout=3000)
    except Exception:
        pass

    candidates = [
        drawer.locator("label.byted-radio:has-text('所有合作的达人')"),
        drawer.locator(".byted-radio-label:has-text('所有合作的达人')"),
        drawer.locator(":text('所有合作的达人')"),
    ]
    for cand in candidates:
        try:
            if cand.count() == 0:
                continue
            target = cand.first
            target.wait_for(state="visible", timeout=2000)
            cls = target.get_attribute("class") or ""
            if "byted-radio-checked" in cls:
                on_progress("  '所有合作的达人' radio already checked.")
                page.wait_for_timeout(400)
                return True
            try:
                target.click(timeout=2500)
            except Exception:
                target.click(timeout=2500, force=True)
            on_progress("  Clicked '所有合作的达人' radio.")
            page.wait_for_timeout(700)
            return True
        except Exception:
            continue
    on_progress("  WARN: could not click '所有合作的达人' radio — search bar may not show")
    return False


def _click_invite_menu_item_if_any(page, on_progress: ProgressCb) -> bool:
    """
    A dropdown menu appeared from the 邀请达人 click. Pick the item that opens
    the in-page invite drawer (NOT 达人广场, which navigates to creator plaza
    in a different page).

    The real menu item is called '合作的达人数' (or similar — match on '合作' +
    '达人'). The ks-dropdown-button menu uses light-DOM slots; byted dropdowns
    use the older menu classes.
    """
    candidates = page.locator(
        "li.menu-item-base.dropdown-item, "
        "[data-testid^='ks-menu-item-'], "
        "[slot^='slot-item-label-'], "
        ".byted-dropdown-menu-item, .byted-dropdown-menu li, "
        ".byted-popover.byted-popover-show .byted-dropdown-item, "
        ".byted-popper-content [role='menuitem']"
    ).all()

    # First pass: prefer items mentioning 合作 + 达人 (the drawer entry)
    for item in candidates:
        try:
            if not item.is_visible(timeout=200):
                continue
            txt = (item.text_content() or "").strip()
            if "广场" in txt or "plaza" in txt.lower():
                continue
            if ("合作" in txt and "达人" in txt) or "邀请新" in txt:
                item.click(timeout=2000)
                page.wait_for_timeout(700)
                on_progress(f"  Clicked menu item: {txt!r}")
                return True
        except Exception:
            continue

    # No matching item — dismiss any open menu so the next click strategy
    # isn't blocked by an overlay.
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
    except Exception:
        pass
    return False


def _dump_detail_page_for_debug(page, plan: InvitePlan, on_progress: ProgressCb) -> None:
    """Write page.content() + URL to .devtools-snapshots so user can share for fix."""
    try:
        snap_dir = paths.data_path(".devtools-snapshots")
        snap_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        safe_name = re.sub(r"[^\w\-]+", "_", plan.project_name)[:40]
        path = snap_dir / f"{ts}-invite-button-not-found-{safe_name}.html"
        html = page.content()
        path.write_text(
            f"<!-- url: {page.url} -->\n"
            f"<!-- project: {plan.project_name!r} id={plan.project_id} -->\n\n"
            + html,
            encoding="utf-8",
        )
        on_progress(f"  Snapshot written: {path}")
    except Exception as exc:
        on_progress(f"  WARN: failed to dump snapshot: {exc}")


def _read_live_remaining_quota(page) -> int | None:
    """Scrape '剩余名额 X/Y' from the open drawer header. Returns X or None."""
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


def _invite_one_creator_in_drawer(
    page, handle: str, on_progress: ProgressCb, i: int, total: int,
) -> str:
    """
    In open drawer: type handle in search → wait for result row → click 邀请.

    Race-condition safe: uses wait_for_function to wait for either result row
    appearing OR empty state, with 6s timeout.
    """
    drawer = page.locator(".byted-drawer-dialog-show").last
    if drawer.count() == 0:
        return "invite_failed:no_drawer"

    search_input = drawer.locator("input[placeholder*='按达人名称搜索']").first
    if search_input.count() == 0:
        return "invite_failed:no_search_input"

    try:
        search_input.click(timeout=2000)
        search_input.fill("")
        page.wait_for_timeout(300)
        search_input.fill(handle)
    except Exception as exc:
        return f"invite_failed:type_search:{exc}"

    # Wait for either: row containing the handle text, OR empty-state marker.
    try:
        page.wait_for_function(
            "(h) => { "
            "  const d = document.querySelector('.byted-drawer-dialog-show'); "
            "  if (!d) return false; "
            "  const cells = d.querySelectorAll('tr.byted-Table-Row td.byted-Table-Cell'); "
            "  for (const c of cells) { "
            "    if ((c.textContent || '').toLowerCase().includes(h.toLowerCase())) return true; "
            "  } "
            "  return !!d.querySelector('.byted-Table-Empty, .byted-empty'); "
            "}",
            arg=handle.lower(),
            timeout=6000,
        )
    except Exception:
        on_progress(f"  [{i}/{total}] {handle}: not_found (search timed out)")
        return "creator_not_found"

    # Now check if specific handle row exists
    target_row = drawer.locator("tr.byted-Table-Row", has_text=handle).first
    try:
        target_row.wait_for(state="attached", timeout=2000)
    except Exception:
        on_progress(f"  [{i}/{total}] {handle}: not_found_in_tiktok")
        return "creator_not_found"

    return _click_invite_link_in_row(target_row, page, handle, on_progress, i, total)


def _click_invite_link_in_row(
    row, page, handle_hint: str, on_progress: ProgressCb, i: int, total: int,
) -> str:
    """Identify action-link state in a drawer row, click 邀请 if eligible."""
    action_cell = row.locator("td.byted-Table-Cell").last
    invited = action_cell.locator("ks-link-1-1-1b:has-text('已邀请'), :text('已邀请')").first
    invite = action_cell.locator("ks-link-1-1-1b:has-text('邀请'), :text-is('邀请')").first

    if invited.count() > 0:
        on_progress(f"  [{i}/{total}] {handle_hint}: already_invited")
        return "creator_already_invited"
    if invite.count() == 0:
        on_progress(f"  [{i}/{total}] {handle_hint}: no_action_link_found")
        return "invite_failed:no_action_link"

    aria = invite.get_attribute("aria-disabled") or ""
    if aria.lower() == "true":
        on_progress(f"  [{i}/{total}] {handle_hint}: disabled")
        return "creator_disabled"

    try:
        invite.click(timeout=3000)
    except Exception as exc:
        return f"invite_failed:click:{exc}"

    # Wait for state change to 已邀请 OR confirmation popover.
    try:
        action_cell.locator(":text('已邀请')").wait_for(state="visible", timeout=4000)
        on_progress(f"  [{i}/{total}] {handle_hint}: invited")
        return "invited"
    except Exception:
        pass

    popover = page.locator(".byted-popover.byted-popover-show").last
    if popover.count() > 0:
        ok = popover.locator("button.byted-confirm-ok")
        if ok.count() > 0:
            try:
                ok.click(timeout=3000)
                try:
                    popover.wait_for(state="hidden", timeout=4000)
                except Exception:
                    pass
                on_progress(f"  [{i}/{total}] {handle_hint}: invited (via popover)")
                return "invited"
            except Exception as exc:
                return f"invite_failed:popover:{exc}"

    toast = _read_error_toast(page)
    if toast:
        on_progress(f"  [{i}/{total}] {handle_hint}: FAIL toast={toast!r}")
        return f"invite_failed:toast:{toast}"

    on_progress(f"  [{i}/{total}] {handle_hint}: invited (state unclear, assuming OK)")
    return "invited"


def _fill_quota_from_all_creators(
    page,
    remaining_quota: int,
    plan: InvitePlan,
    history_db: Path,
    delay_min: float,
    delay_max: float,
    on_progress: ProgressCb,
) -> int:
    """
    Switch to '所有合作的达人' sub-tab in the open drawer. Pick `remaining_quota`
    creators at random across the full pager (random page + shuffled rows
    within each page) so the same top-of-page creators don't get spammed
    across many random-fallback projects.

    Returns the count actually invited. Records each to history with a
    'random_fallback' marker in the status.
    """
    drawer = page.locator(".byted-drawer-dialog-show").last
    if drawer.count() == 0:
        return 0

    # Drawer should already be on '所有合作的达人' view from drawer-open step,
    # but ensure it (idempotent — no-op if already checked).
    _select_all_collaborated_filter(page, on_progress)

    # Clear any leftover search filter so all creators are visible
    search_input = drawer.locator("input[placeholder*='按达人名称搜索']").first
    if search_input.count() > 0:
        try:
            search_input.fill("")
            page.wait_for_timeout(500)
        except Exception:
            pass

    # Wait for table to render
    try:
        page.wait_for_selector(
            ".byted-drawer-dialog-show tr.byted-Table-Row td.byted-Table-Cell",
            timeout=6000,
        )
    except Exception:
        on_progress("    no rows in 所有合作的达人 view")
        return 0
    page.wait_for_timeout(800)

    total_pages = _read_pager_total_pages(drawer)
    on_progress(f"    Pager has {total_pages} page(s) in 所有合作的达人 tab.")

    invited_extra = 0
    seen_handles: set[str] = set()
    exhausted_pages: set[int] = set()
    # Cap on how many random page-visits we'll do to avoid infinite spin.
    max_visits = max(remaining_quota * 4, 12)
    visits = 0

    while invited_extra < remaining_quota and visits < max_visits:
        visits += 1

        # Pick a random page we haven't exhausted yet (if total pages known).
        eligible_pages = [
            p for p in range(1, total_pages + 1) if p not in exhausted_pages
        ]
        if not eligible_pages:
            on_progress("    All pages exhausted in 所有合作的达人.")
            break
        target_page = random.choice(eligible_pages)

        if not _navigate_drawer_to_page(page, drawer, target_page):
            on_progress(f"    WARN: could not jump to page {target_page}; marking exhausted")
            exhausted_pages.add(target_page)
            continue
        page.wait_for_timeout(600)

        # Shuffle row order so we don't always invite the top of each page
        rows = drawer.locator("tr.byted-Table-Row").all()
        rows = [r for r in rows if r.locator("td.byted-Table-Cell").count() > 0]
        random.shuffle(rows)

        page_yielded_one = False
        rows_already = 0
        rows_disabled = 0
        rows_no_link = 0
        rows_invitable_seen = 0

        for row in rows:
            if invited_extra >= remaining_quota:
                break
            try:
                row_text = (row.text_content() or "").strip()
            except Exception:
                continue
            handle_hint = row_text[:40]
            if handle_hint in seen_handles:
                continue

            action_cell = row.locator("td.byted-Table-Cell").last
            if action_cell.locator(":text('已邀请')").count() > 0:
                seen_handles.add(handle_hint)
                rows_already += 1
                continue
            invite_link = action_cell.locator(
                "ks-link-1-1-1b:has-text('邀请'), :text-is('邀请')"
            ).first
            if invite_link.count() == 0:
                seen_handles.add(handle_hint)
                rows_no_link += 1
                continue
            aria = invite_link.get_attribute("aria-disabled") or ""
            if aria.lower() == "true":
                seen_handles.add(handle_hint)
                rows_disabled += 1
                continue

            rows_invitable_seen += 1
            status = _click_invite_link_in_row(
                row, page, handle_hint, on_progress,
                invited_extra + 1, remaining_quota,
            )
            seen_handles.add(handle_hint)
            if status == "invited":
                invited_extra += 1
                page_yielded_one = True
                _record_one_invite(
                    history_db, plan, creator_id="",
                    note=f"random_fallback:p{target_page}:{handle_hint[:30]}",
                )
                _random_sleep(page, delay_min, delay_max)
                break  # one invite per page-visit; next loop picks a new page
            elif status.startswith("invite_failed:"):
                continue

        if not page_yielded_one:
            on_progress(
                f"    page {target_page}: {len(rows)} rows total / "
                f"已邀请={rows_already} disabled={rows_disabled} "
                f"no_link={rows_no_link} invitable_tried={rows_invitable_seen}"
            )
            exhausted_pages.add(target_page)

    # If we couldn't invite ANY random creators, dump drawer HTML for debug
    if invited_extra == 0:
        try:
            snap_dir = paths.data_path(".devtools-snapshots")
            snap_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d-%H%M%S")
            safe_name = re.sub(r"[^\w\-]+", "_", plan.project_name)[:40]
            path = snap_dir / f"{ts}-random-fallback-empty-{safe_name}.html"
            drawer_html = drawer.evaluate("(el) => el.outerHTML")
            path.write_text(
                f"<!-- project: {plan.project_name!r} id={plan.project_id} -->\n"
                f"<!-- total_pages={total_pages} remaining_quota={remaining_quota} -->\n\n"
                + drawer_html,
                encoding="utf-8",
            )
            on_progress(f"  Random fallback yielded 0 — drawer dumped: {path}")
        except Exception as exc:
            on_progress(f"  Random fallback yielded 0 (snapshot failed: {exc})")

    return invited_extra


_PAGER_ITEM_SEL = "li.byted-pager-item, li.ks-pager-item, .byted-pager-item, .ks-pager-item"
_PAGER_ACTIVE_SEL = (
    "li.byted-pager-item-active, li.ks-pager-item-active, "
    ".byted-pager-item-active, .ks-pager-item-active"
)
_PAGER_NEXT_ICON_SEL = ".byted-icon-right, .ks-icon-right"
_PAGER_PREV_ICON_SEL = ".byted-icon-left, .ks-icon-left"


def _read_pager_total_pages(drawer) -> int:
    """
    Return total page count from drawer pager. Returns 1 if no pager (single
    page of data — common case). Parses the largest digit-only pager item.
    """
    items = drawer.locator(_PAGER_ITEM_SEL).all()
    if not items:
        return 1
    max_num = 0
    for item in items:
        if item.locator(f"{_PAGER_NEXT_ICON_SEL}, {_PAGER_PREV_ICON_SEL}").count() > 0:
            continue
        try:
            txt = (item.text_content() or "").strip()
        except Exception:
            continue
        if txt.isdigit():
            n = int(txt)
            if n > max_num:
                max_num = n
    return max_num if max_num > 0 else 1


def _navigate_drawer_to_page(page, drawer, target_page: int) -> bool:
    """
    Jump the drawer's pager to `target_page`. Returns True even when no
    pager is present (single-page table) and target is 1 — that case
    means 'already on the only page'.
    """
    # Single-page table — no pager rendered. Target 1 is trivially satisfied.
    items_top = drawer.locator(_PAGER_ITEM_SEL).all()
    if not items_top and target_page == 1:
        return True

    # Already on target page?
    active = drawer.locator(_PAGER_ACTIVE_SEL).first
    if active.count() > 0:
        try:
            cur_txt = (active.text_content() or "").strip()
            if cur_txt.isdigit() and int(cur_txt) == target_page:
                return True
        except Exception:
            pass

    # Try direct click on the numbered item
    for item in items_top:
        if item.locator(f"{_PAGER_NEXT_ICON_SEL}, {_PAGER_PREV_ICON_SEL}").count() > 0:
            continue
        try:
            if (item.text_content() or "").strip() == str(target_page):
                item.click(timeout=2500)
                page.wait_for_timeout(700)
                return True
        except Exception:
            continue

    # Walk next/prev arrows to the target (cap clicks)
    for _ in range(80):
        active = drawer.locator(_PAGER_ACTIVE_SEL).first
        if active.count() == 0:
            break
        try:
            cur = int((active.text_content() or "0").strip() or "0")
        except ValueError:
            break
        if cur == target_page:
            return True
        direction = _PAGER_NEXT_ICON_SEL if cur < target_page else _PAGER_PREV_ICON_SEL
        nav = None
        for item in drawer.locator(_PAGER_ITEM_SEL).all():
            if item.locator(direction).count() > 0:
                cls = item.get_attribute("class") or ""
                if "disabled" in cls.lower():
                    return False
                nav = item
                break
        if nav is None:
            return False
        try:
            nav.click(timeout=2500)
            page.wait_for_timeout(600)
        except Exception:
            return False
    return False


def _record_one_invite(
    history_db: Path,
    plan: InvitePlan,
    creator_id: str = "",
    handle: str = "",
    note: str = "",
) -> None:
    """Write a single 'invited' assignment row."""
    status = "invited" if not note else f"invited:{note}"
    history.record_assignment(
        history_db,
        Assignment(
            project_name=plan.project_name,
            project_id=plan.project_id,
            creator_id=creator_id or handle or "",
            accepted_at=datetime.now(),
            status=status,
        ),
    )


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


def _random_sleep(page, lo: float, hi: float) -> None:
    if hi <= 0:
        return
    secs = random.uniform(lo, hi)
    page.wait_for_timeout(int(secs * 1000))
