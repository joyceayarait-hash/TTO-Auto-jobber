"""
M4: creator pool loading + project↔creator matching.

Pure-function module: no Playwright, no CLI, no I/O side effects beyond
reading the creators xlsx. All side effects (browser drive, history writes)
happen in scrape/invite.py and cli.py.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from . import history


@dataclass(frozen=True)
class PoolCreator:
    """One row from a per-region sheet of creators.xlsx, normalized for matching."""
    handle: str
    user_id: str
    region_country: str       # e.g. "美国" — matches M3 collection 「国家」 column
    tags: frozenset[str]      # normalized category tokens, e.g. {"app", "游戏"}
    followers_raw: str = ""   # e.g. "59.2K" (display only)
    credit_score: int = 0     # 0 if unparseable; used to rank candidates


@dataclass
class InvitePlan:
    """One project's invite plan: who to invite, who fell back, who was skipped."""
    project_id: str
    project_name: str
    region_country: str       # M3 collection 「国家」 (e.g. "美国"); used for creator-pool keying
    ai_category: str
    # Slots left to invite for this project = original 名额 - already_invited_count.
    quota_remaining: int
    # Count of creators already invited to this project (from history.sqlite).
    # Used to display "项目名额" correctly in invite report.
    already_invited_count: int = 0
    # TikTok One URL region slug (e.g. "us_ttp" / "eu_ttp" / "row"). Used by
    # scrape/invite.py to navigate to the right region's cooperation tab.
    # Empty for legacy collection xlsx pre-multi-region; caller falls back to
    # the first configured region URL.
    region_slug: str = ""
    # Real project detail-page URL (column 项目网址 in collection xlsx, captured
    # by M3 / recover-cooperation). Used by scrape/invite.py to navigate
    # directly to the project page instead of searching cooperation tab.
    project_url: str = ""
    preferred: list[PoolCreator] = field(default_factory=list)   # matched via ai_to_preferred_tags
    fallback: list[PoolCreator] = field(default_factory=list)    # matched only via fallback_to_any
    skipped_reason: str = ""   # set when this project can't be invited at all
    # M4.4 fills these after Playwright execution:
    #   key   = creator.handle
    #   value = status string ("invited" / "creator_disabled" / "creator_already_invited"
    #                          / "creator_not_found" / "invite_failed:{reason}"
    #                          / "skipped:quota_exhausted")
    # M4.3 dry-run leaves it empty; report writer defaults to "planned".
    creator_status: dict[str, str] = field(default_factory=dict)

    @property
    def all_picks(self) -> list[PoolCreator]:
        return self.preferred + self.fallback

    @property
    def original_quota(self) -> int:
        return self.quota_remaining + self.already_invited_count


# ---------- normalization ----------

def normalize_category_tags(raw: object) -> frozenset[str]:
    """
    Turn a creator's 「达人垂类」 cell into a set of comparable tokens.

    Rules (deliberately strict — the yaml is authoritative on what AI categories
    map to which tags, so this layer just produces a clean set):
      1. lowercase everything
      2. split on `/` `、` `，` `,`
      3. strip whitespace and trailing 「类」 per token
      4. drop empty tokens
    """
    if raw is None:
        return frozenset()
    text = str(raw).lower().strip()
    if not text:
        return frozenset()
    parts: list[str] = [text]
    for sep in ("/", "、", "，", ","):
        parts = [p for chunk in parts for p in chunk.split(sep)]
    tokens: set[str] = set()
    for p in parts:
        p = p.strip()
        if p.endswith("类"):
            p = p[:-1].strip()
        if p:
            tokens.add(p)
    return frozenset(tokens)


def _parse_credit_score(raw: object) -> int:
    if raw is None:
        return 0
    try:
        return int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return 0


# ---------- loader ----------

def load_creator_pool(
    xlsx_path: Path,
    sheet_to_country: dict[str, str],
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, list[PoolCreator]]:
    """
    Read creators.xlsx and return {country_name: [PoolCreator, ...]}.

    Only sheets listed in `sheet_to_country` are read; others (project
    tracking sheets like 文女士/XLD/GJ) are ignored.

    Column layout assumed (1-based):
      col 1: 达人名称 (handle)         — required, else row skipped
      col 3: User_id                  — used as creator_id in history
      col 5: 信用分                    — int (for sort priority)
      col 6: 粉丝数                    — display only
      col 7: 达人垂类                  — normalized into tags

    Missing optional columns (or unparseable values) degrade silently to
    empty/zero — they're not load-blocking.
    """
    log = on_progress or (lambda _m: None)
    if not xlsx_path.exists():
        raise FileNotFoundError(f"Creator pool xlsx not found: {xlsx_path}")

    import openpyxl
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    out: dict[str, list[PoolCreator]] = {}
    for sheet_name, country in sheet_to_country.items():
        if sheet_name not in wb.sheetnames:
            log(f"WARN: creators.xlsx has no sheet named {sheet_name!r}; skipping {country}.")
            continue
        ws = wb[sheet_name]
        creators: list[PoolCreator] = []
        rows = ws.iter_rows(min_row=2, values_only=True)
        for raw_row in rows:
            row = list(raw_row) + [None] * max(0, 7 - len(raw_row))
            handle_raw = row[0]
            if handle_raw is None or str(handle_raw).strip() == "":
                continue
            handle = str(handle_raw).strip().lstrip("@")
            user_id_raw = row[2]
            user_id = ""
            if user_id_raw is not None:
                if isinstance(user_id_raw, float) and user_id_raw.is_integer():
                    user_id = str(int(user_id_raw))
                else:
                    user_id = str(user_id_raw).strip()
            credit = _parse_credit_score(row[4])
            followers = str(row[5]).strip() if row[5] not in (None, "") else ""
            tags = normalize_category_tags(row[6])
            creators.append(PoolCreator(
                handle=handle,
                user_id=user_id,
                region_country=country,
                tags=tags,
                followers_raw=followers,
                credit_score=credit,
            ))
        out[country] = creators
        log(f"Loaded {len(creators)} creators from sheet {sheet_name!r} ({country}).")
    wb.close()
    return out


# ---------- matching ----------

def _preferred_tag_set(cfg_invite: dict, ai_category: str) -> frozenset[str]:
    """Look up AI category → preferred-tag list in yaml, return as frozenset."""
    mapping = (cfg_invite or {}).get("ai_to_preferred_tags") or {}
    raw = mapping.get(ai_category) or []
    return frozenset(str(t).strip().lower() for t in raw if str(t).strip())


def plan_invites_for_project(
    project_id: str,
    project_name: str,
    region_country: str,
    ai_category: str,
    quota_remaining: int,
    creator_pool: list[PoolCreator],
    already_invited_ids: set[str],
    cfg_invite: dict,
) -> InvitePlan:
    """
    Pure function: decide who to invite to one project.

    Two-layer logic:
      1. Try creators whose tag set intersects `ai_to_preferred_tags[ai_category]`.
      2. If still short of quota AND fallback_to_any is true, fill the gap from
         any remaining (un-invited, not-already-picked) creator in the region pool.

    Ranking inside each layer: higher credit_score first, then lexicographic
    handle for stable output.

    Returns an InvitePlan. Caller handles writing the report / driving Playwright.
    """
    plan = InvitePlan(
        project_id=project_id,
        project_name=project_name,
        region_country=region_country,
        ai_category=ai_category,
        quota_remaining=quota_remaining,
    )

    if quota_remaining <= 0:
        plan.skipped_reason = "quota_remaining <= 0"
        return plan

    if not creator_pool:
        plan.skipped_reason = f"no creators in region {region_country!r}"
        return plan

    eligible = [c for c in creator_pool if c.user_id and c.user_id not in already_invited_ids]
    if not eligible:
        plan.skipped_reason = "all creators in this region already invited to this project"
        return plan

    preferred_tags = _preferred_tag_set(cfg_invite, ai_category)

    def rank(c: PoolCreator) -> tuple[int, str]:
        return (-c.credit_score, c.handle)

    # NOTE: We deliberately do NOT slice preferred/fallback at quota_remaining.
    # invite.py walks all_picks and stops when invited_count reaches quota OR
    # the list is exhausted. This way, if a handle is not found on TikTok
    # (creator_not_found), invite.py just keeps pulling the next ranked
    # candidate from the same tag group before falling back to random.
    if preferred_tags:
        matched = [c for c in eligible if c.tags & preferred_tags]
        matched.sort(key=rank)
        plan.preferred = matched
    picked_handles = {c.handle for c in plan.preferred}

    fallback_on = bool((cfg_invite or {}).get("fallback_to_any", True))
    if fallback_on:
        leftover = [c for c in eligible if c.handle not in picked_handles]
        leftover.sort(key=rank)
        plan.fallback = leftover

    if not plan.all_picks:
        if preferred_tags and not fallback_on:
            plan.skipped_reason = (
                f"no creators in {region_country!r} match preferred tags {sorted(preferred_tags)}, "
                "and fallback_to_any is off"
            )
        elif not preferred_tags and not fallback_on:
            plan.skipped_reason = (
                f"AI category {ai_category!r} has no preferred tags, "
                "and fallback_to_any is off"
            )
        else:
            plan.skipped_reason = "no eligible creators left (all may be invited already)"

    return plan


# ---------- orchestration: today's accepted projects → plans ----------

def _row_int(value: object, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _parse_accept_date(raw: object) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw).strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s).date()
    except ValueError:
        try:
            return datetime.strptime(s[:10], "%Y-%m-%d").date()
        except ValueError:
            return None


def build_today_plans(
    collection_rows: list[dict],
    creator_pool: dict[str, list[PoolCreator]],
    history_db: Path,
    cfg_invite: dict,
    today: date | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> list[InvitePlan]:
    """
    For each project accepted today, build an InvitePlan.

    `collection_rows` is the dict-form of a `data/accepted/*-accepted.xlsx`
    (use pandas `df.to_dict('records')`). Each row needs at least:
      接受时间, 项目名, 项目ID, 国家, AI 类型, 名额.

    Returns one plan per today's project (including ones we end up skipping
    — caller can write them all into the report so user knows why).
    """
    log = on_progress or (lambda _m: None)
    today = today or date.today()

    plans: list[InvitePlan] = []
    for row in collection_rows:
        accept_date = _parse_accept_date(row.get("接受时间"))
        if accept_date != today:
            continue
        project_id = str(row.get("项目ID") or "").strip()
        project_name = str(row.get("项目名") or "").strip()
        country = str(row.get("国家") or "").strip()
        ai_cat = str(row.get("AI 类型") or "").strip() or "其他"
        original_quota = _row_int(row.get("名额"), default=0)
        region_slug = str(row.get("region") or "").strip()
        project_url = str(row.get("项目网址") or "").strip()

        already_invited = history.creators_assigned_to_project(history_db, project_id)
        quota_remaining = max(original_quota - len(already_invited), 0)

        pool = creator_pool.get(country, [])
        if not pool:
            plan = InvitePlan(
                project_id=project_id,
                project_name=project_name,
                region_country=country,
                ai_category=ai_cat,
                quota_remaining=quota_remaining,
                already_invited_count=len(already_invited),
                region_slug=region_slug,
                project_url=project_url,
                skipped_reason=f"no creator pool for region {country!r} "
                               f"(check runtime.yaml invite.creator_sheets)",
            )
            plans.append(plan)
            log(f"SKIP {project_name} — no pool for {country!r}")
            continue

        plan = plan_invites_for_project(
            project_id=project_id,
            project_name=project_name,
            region_country=country,
            ai_category=ai_cat,
            quota_remaining=quota_remaining,
            creator_pool=pool,
            already_invited_ids=already_invited,
            cfg_invite=cfg_invite,
        )
        plan.already_invited_count = len(already_invited)
        plan.region_slug = region_slug
        plan.project_url = project_url
        plans.append(plan)
        log(
            f"{project_name}: quota={quota_remaining} "
            f"preferred={len(plan.preferred)} fallback={len(plan.fallback)} "
            + (f"SKIP={plan.skipped_reason}" if plan.skipped_reason else "")
        )

    return plans
