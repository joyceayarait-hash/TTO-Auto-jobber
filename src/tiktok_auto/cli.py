from __future__ import annotations

import json
import sys
import traceback
from datetime import datetime
from pathlib import Path

import click
from rich.console import Console

from . import history, io_excel, match, paths
from .config import ConfigError, load_runtime_config
from .llm import cost as llm_cost
from .models import Assignment
from .scrape import (
    AcceptError,
    InviteError,
    ScrapeError,
    capture_cooperation,
    process_decisions,
    process_invites,
    scrape_pending,
)
from .scrape.browser import headed_chromium
from .scrape.regions import slug_index

console = Console()


def _load_cfg() -> dict:
    try:
        return load_runtime_config()
    except ConfigError as e:
        raise click.ClickException(str(e)) from e


def _start_run_log(command: str) -> Path:
    """
    Create a timestamped log file for this CLI run. Installs sys.excepthook
    so any unhandled exception (Playwright crash, Python KeyError, etc.) is
    written to the log BEFORE the process exits — guaranteeing post-mortem
    evidence even if the console window gets wiped by the run.bat menu loop.
    """
    log_dir = paths.data_path("logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    log_path = log_dir / f"{stamp}-{command}.log"
    log_path.write_text(
        f"# {command} run started at {datetime.now().isoformat()}\n",
        encoding="utf-8",
    )

    prev_hook = sys.excepthook

    def _crash_hook(exctype, value, tb):
        try:
            with log_path.open("a", encoding="utf-8") as f:
                f.write(
                    f"\n--- UNHANDLED EXCEPTION at "
                    f"{datetime.now().isoformat()} ---\n"
                )
                f.write("".join(traceback.format_exception(exctype, value, tb)))
                f.write("--- END ---\n")
        except Exception:
            pass
        prev_hook(exctype, value, tb)

    sys.excepthook = _crash_hook
    return log_path


def _make_logged_progress(log_path: Path):
    """
    Tee on_progress: print to console (cyan) AND append to the run log file.
    Each line is timestamped + flushed immediately — survives crashes.
    """
    def fn(msg: str) -> None:
        console.print(f"[cyan]{msg}[/cyan]")
        try:
            with log_path.open("a", encoding="utf-8") as f:
                f.write(f"{datetime.now().strftime('%H:%M:%S')} | {msg}\n")
        except Exception:
            pass
    return fn


@click.group()
@click.version_option()
def cli() -> None:
    """TikTok One semi-automated order processing pipeline."""


def _wait_for_login_via_stdin() -> None:
    click.echo(
        "\n>>> Confirm you are logged in and on the project list page.\n"
        ">>> Press Enter to continue (Ctrl+C to abort)... ",
        nl=False,
    )
    try:
        input()
    except (EOFError, KeyboardInterrupt) as exc:
        raise click.Abort() from exc


@cli.command()
@click.option("--limit", type=int, default=None, help="Only fetch the first N orders (debug).")
@click.option(
    "--skip-llm",
    is_flag=True,
    help="Skip translation + AI classification (for testing scrape only).",
)
def scrape(limit: int | None, skip_llm: bool) -> None:
    """[M1] Open headed Chromium, wait for login, then scrape pending tab to JSON."""
    log_path = _start_run_log("scrape")
    console.print(f"[dim]Log: {log_path}[/dim]")
    cfg = _load_cfg()
    try:
        out = scrape_pending(
            cfg,
            limit=limit,
            on_progress=_make_logged_progress(log_path),
            on_login_ready=_wait_for_login_via_stdin,
            skip_enrich=skip_llm,
        )
    except (ConfigError, ScrapeError) as e:
        raise click.ClickException(str(e)) from e
    console.print(f"[green]Wrote {out}[/green]")
    console.print(f"[dim]Full log: {log_path}[/dim]")


@cli.command("make-review")
@click.argument(
    "orders_json",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=False,
    default=None,
)
@click.option(
    "--out",
    "out_path",
    type=click.Path(path_type=Path),
    default=None,
    help="Output xlsx path. Defaults to data/reviews/{date}-review.xlsx.",
)
def make_review_cmd(orders_json: Path | None, out_path: Path | None) -> None:
    """[M2] Read a scrape JSON and emit a lightweight xlsx for human Y/N review."""
    cfg = _load_cfg()
    orders_dir = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("orders_dir") or "data/orders"
    )

    if orders_json is None:
        candidates = sorted(orders_dir.glob("*-pending.json"))
        if not candidates:
            raise click.ClickException(
                f"No *-pending.json files in {orders_dir}. "
                "Run `tiktok scrape` first, or pass a path explicitly."
            )
        orders_json = candidates[-1]
        console.print(f"[cyan]Using latest scrape: {orders_json}[/cyan]")

    with orders_json.open("r", encoding="utf-8") as f:
        orders = json.load(f)

    if out_path is None:
        reviews_dir = paths.resolve_from_root(
            (cfg.get("paths") or {}).get("reviews_dir") or "data/reviews"
        )
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
        out_path = reviews_dir / f"{stamp}-review.xlsx"

    history_db = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("history_db") or "data/history.sqlite"
    )

    written = io_excel.write_review_sheet(orders, history_db, out_path)
    console.print(f"[green]Wrote review sheet: {written}[/green]")
    console.print(
        f"[cyan]{len(orders)} rows. Fill the 'accept' column with Y/N, "
        f"then run `tiktok accept {written.name}` (M3, not yet implemented).[/cyan]"
    )


def _wait_for_manual_step(prompt: str) -> None:
    console.print(f"\n[yellow]>>> {prompt}[/yellow]")
    try:
        input("    Press Enter when done... ")
    except (EOFError, KeyboardInterrupt) as exc:
        raise click.Abort() from exc


@cli.command("process")
@click.argument(
    "reviewed_xlsx",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option(
    "--confirm",
    is_flag=True,
    help="Actually execute. Without this flag the command is a dry-run.",
)
def process_cmd(reviewed_xlsx: Path, confirm: bool) -> None:
    """[M3] Execute review decisions: accept rows marked Y, reject rows marked N."""
    log_path = _start_run_log("process")
    console.print(f"[dim]Log: {log_path}[/dim]")
    cfg = _load_cfg()

    reviewed = io_excel.read_review_sheet(reviewed_xlsx)
    to_accept = [r for r in reviewed if r.decision == "accept"]
    to_reject = [r for r in reviewed if r.decision == "reject"]
    to_skip = [r for r in reviewed if r.decision == "skip"]

    console.print(
        f"[cyan]Reviewed file has {len(reviewed)} rows: "
        f"{len(to_accept)} accept (Y), {len(to_reject)} reject (N), "
        f"{len(to_skip)} skip (blank).[/cyan]"
    )
    if to_accept:
        console.print("[green]Will ACCEPT:[/green]")
        for i, r in enumerate(to_accept, 1):
            console.print(f"  {i}. {r.project_name}  ({r.brand})")
    if to_reject:
        console.print("[red]Will REJECT:[/red]")
        for i, r in enumerate(to_reject, 1):
            console.print(f"  {i}. {r.project_name}  ({r.brand})")

    if not to_accept and not to_reject:
        console.print("[yellow]No actionable rows. Done.[/yellow]")
        return

    if not confirm:
        console.print(
            "\n[yellow]Dry-run only. Re-run with --confirm to execute.[/yellow]"
        )
        return

    console.print(
        f"\n[bold red]ABOUT TO ACCEPT {len(to_accept)} AND REJECT {len(to_reject)} ORDERS. "
        f"This is irreversible.[/bold red]"
    )
    try:
        input("Type Enter to proceed, or Ctrl+C to abort: ")
    except (EOFError, KeyboardInterrupt) as exc:
        raise click.Abort() from exc

    # Best-effort: load labels from the latest scrape JSON so collection xlsx
    # gets contact info / preference / video guide / etc filled in. Pure
    # supplement — process still works without it.
    orders_json = _pick_latest_orders_json(cfg)
    labels_by_name = _load_labels_from_scrape_json(orders_json) if orders_json else {}
    if labels_by_name:
        console.print(
            f"[cyan]Loaded labels for {len(labels_by_name)} projects "
            f"from {orders_json.name}.[/cyan]"
        )

    try:
        results = process_decisions(
            reviewed,
            cfg,
            on_progress=_make_logged_progress(log_path),
            on_login_ready=_wait_for_login_via_stdin,
            on_manual_step=_wait_for_manual_step,
            labels_by_name=labels_by_name,
        )
    except (ConfigError, AcceptError) as e:
        raise click.ClickException(str(e)) from e

    accepted_results = [
        r for r in results
        if r.status in ("accepted", "matched", "matched_no_detail")
    ]
    accepted_dir = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("accepted_dir") or "data/accepted"
    )
    month_xlsx = accepted_dir / f"{datetime.now().strftime('%Y-%m')}-accepted.xlsx"
    if accepted_results:
        io_excel.append_to_collection(accepted_results, month_xlsx)

    history_db = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("history_db") or "data/history.sqlite"
    )
    history.init_db(history_db)
    for r in results:
        if r.accepted_at is None:
            continue
        history.record_assignment(
            history_db,
            Assignment(
                project_name=r.reviewed.project_name,
                accepted_at=r.accepted_at,
                status=r.status,
                project_id=r.project_id,
            ),
        )

    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    if accepted_results:
        console.print(f"\n[green]Done. Collection: {month_xlsx}[/green]")
    else:
        console.print("\n[green]Done. (No accepts succeeded, so no collection update.)[/green]")
    console.print(
        "[cyan]Status counts: " + ", ".join(f"{k}={v}" for k, v in counts.items()) + "[/cyan]"
    )


@cli.command("fill")
@click.option(
    "--tracking",
    "tracking_xlsx",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
    help="Your existing tracking xlsx (will be modified in place; backup is auto).",
)
@click.option(
    "--collection",
    "collection_xlsx",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="M3 collection xlsx. Defaults to the latest data/accepted/*-accepted.xlsx.",
)
@click.option(
    "--confirm",
    is_flag=True,
    help="Actually write. Without this flag the command is a dry-run.",
)
def fill_cmd(
    tracking_xlsx: Path, collection_xlsx: Path | None, confirm: bool
) -> None:
    """[M5] Sync M3 collection xlsx into your tracking xlsx (in-place, with backup)."""
    cfg = _load_cfg()
    if collection_xlsx is None:
        accepted_dir = paths.resolve_from_root(
            (cfg.get("paths") or {}).get("accepted_dir") or "data/accepted"
        )
        candidates = sorted(accepted_dir.glob("*-accepted.xlsx"))
        if not candidates:
            raise click.ClickException(
                f"No *-accepted.xlsx files in {accepted_dir}. "
                "Run `tiktok process` first, or pass --collection explicitly."
            )
        collection_xlsx = candidates[-1]
        console.print(f"[cyan]Using latest collection: {collection_xlsx}[/cyan]")

    try:
        report = io_excel.fill_tracking_sheet(
            collection_xlsx,
            tracking_xlsx,
            cfg,
            dry_run=not confirm,
            on_progress=lambda m: console.print(f"[cyan]{m}[/cyan]"),
        )
    except io_excel.FillError as e:
        raise click.ClickException(str(e)) from e

    label = "DRY-RUN" if not confirm else "FILL"
    console.print(
        f"\n[green]{label} report:[/green] "
        f"updated={report.updated}, added={report.added}, "
        f"skipped_no_id={report.skipped_no_id}"
    )
    if report.backup_path:
        console.print(f"[cyan]Backup: {report.backup_path}[/cyan]")
    if report.warnings:
        console.print(f"[yellow]Warnings ({len(report.warnings)}):[/yellow]")
        for w in report.warnings[:20]:
            console.print(f"  - {w}")
        if len(report.warnings) > 20:
            console.print(f"  ... ({len(report.warnings) - 20} more)")
    if not confirm:
        console.print("\n[yellow]Dry-run only. Re-run with --confirm to write.[/yellow]")


def _load_labels_from_scrape_json(orders_json: Path | None) -> dict[str, dict]:
    """Build {project_name: _labels} from a scrape JSON. Empty dict if path missing."""
    if orders_json is None or not orders_json.exists():
        return {}
    data = json.loads(orders_json.read_text(encoding="utf-8"))
    out: dict[str, dict] = {}
    for order in data:
        name = str(order.get("project_name") or "").strip()
        labels = order.get("_labels") or {}
        if name and labels:
            out[name] = labels
    return out


def _pick_latest_orders_json(cfg: dict) -> Path | None:
    orders_dir = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("orders_dir") or "data/orders"
    )
    candidates = sorted(orders_dir.glob("*-pending.json"))
    return candidates[-1] if candidates else None


@cli.command("recover-cooperation")
@click.argument(
    "reviewed_xlsx",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option(
    "--orders-json",
    "orders_json",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Scrape JSON to recover labels from. Defaults to the latest *-pending.json.",
)
def recover_cooperation_cmd(reviewed_xlsx: Path, orders_json: Path | None) -> None:
    """
    Recover: re-pair accept=Y rows to cooperation tab entries without clicking
    accept again. Use this when `process --confirm` succeeded at accepting but
    failed to match (status=unmatched) in the cooperation tab.
    """
    log_path = _start_run_log("recover-cooperation")
    console.print(f"[dim]Log: {log_path}[/dim]")
    cfg = _load_cfg()

    reviewed = io_excel.read_review_sheet(reviewed_xlsx)
    accept_rows = [r for r in reviewed if r.decision == "accept"]
    if not accept_rows:
        raise click.ClickException("No accept=Y rows in the review xlsx; nothing to recover.")

    if orders_json is None:
        orders_json = _pick_latest_orders_json(cfg)
        if orders_json:
            console.print(f"[cyan]Using latest scrape JSON: {orders_json}[/cyan]")
        else:
            console.print(
                "[yellow]No scrape JSON found in data/orders/. "
                "Cooperation will get project_id + region only; labels will be empty.[/yellow]"
            )
    labels_by_name = _load_labels_from_scrape_json(orders_json)

    from .scrape.accept import _group_reviewed_by_region

    slug_map = slug_index(cfg)
    if not slug_map:
        raise click.ClickException(
            "runtime.yaml scrape.regions / start_url is empty — cannot navigate."
        )
    grouped = _group_reviewed_by_region(accept_rows, slug_map)
    nonempty = [(d, u, s, rs) for d, u, s, rs in grouped if rs]
    if not nonempty:
        raise click.ClickException("Nothing actionable across configured regions.")

    user_data_dir = paths.resolve_from_root(cfg["scrape"]["user_data_dir"])
    timeout_ms = int((cfg.get("scrape") or {}).get("page_timeout_sec", 30)) * 1000
    first_url = nonempty[0][1]

    console.print(
        f"[cyan]Recovering {sum(len(r) for *_, r in nonempty)} accept=Y rows "
        f"across {len(nonempty)} region(s).[/cyan]"
    )

    from .models import AcceptResult

    all_results: list[AcceptResult] = []
    with headed_chromium(user_data_dir, first_url, timeout_ms) as (_ctx, page):
        console.print(f"[cyan]Browser opened at {first_url}.[/cyan]")
        _wait_for_login_via_stdin()

        for region_idx, (display, url, slug, region_rows) in enumerate(nonempty, 1):
            console.print(
                f"\n[cyan]=== region {region_idx}/{len(nonempty)}: "
                f"{display} ({slug}) — {len(region_rows)} rows ===[/cyan]"
            )
            if region_idx > 1:
                page.goto(url)
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    page.wait_for_timeout(1500)

            # Synthesize AcceptResult objects so capture_cooperation can mutate them
            region_results = [
                AcceptResult(
                    reviewed=ro,
                    status="accepted",   # treat as already-accepted
                    accepted_at=datetime.now(),
                )
                for ro in region_rows
            ]
            try:
                capture_cooperation(
                    page, region_results, cfg,
                    on_progress=_make_logged_progress(log_path),
                    on_manual_step=_wait_for_manual_step,
                    labels_by_name=labels_by_name,
                )
            except (ConfigError, AcceptError) as e:
                raise click.ClickException(str(e)) from e
            all_results.extend(region_results)

    # Write to collection xlsx + history (same as process_decisions tail)
    matched = [r for r in all_results if r.status in ("matched", "matched_no_detail")]
    accepted_dir = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("accepted_dir") or "data/accepted"
    )
    month_xlsx = accepted_dir / f"{datetime.now().strftime('%Y-%m')}-accepted.xlsx"
    if matched:
        io_excel.append_to_collection(matched, month_xlsx)

    history_db = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("history_db") or "data/history.sqlite"
    )
    history.init_db(history_db)
    for r in matched:
        if r.accepted_at is None:
            continue
        history.record_assignment(
            history_db,
            Assignment(
                project_name=r.reviewed.project_name,
                accepted_at=r.accepted_at,
                status=r.status,
                project_id=r.project_id,
            ),
        )

    counts: dict[str, int] = {}
    for r in all_results:
        counts[r.status] = counts.get(r.status, 0) + 1
    console.print(
        "\n[green]Recovery summary:[/green] "
        + ", ".join(f"{k}={v}" for k, v in counts.items())
    )
    console.print(f"[dim]Full log: {log_path}[/dim]")
    if matched:
        console.print(f"[green]Collection updated: {month_xlsx}[/green]")
    else:
        console.print("[yellow]Nothing matched; no collection update.[/yellow]")


@cli.command("invite")
@click.option(
    "--collection",
    "collection_xlsx",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="M3 collection xlsx. Defaults to the latest data/accepted/*-accepted.xlsx.",
)
@click.option(
    "--confirm",
    is_flag=True,
    help="Actually send invites via Playwright (M4.4). Without this, dry-run only.",
)
def invite_cmd(collection_xlsx: Path | None, confirm: bool) -> None:
    """[M4] Plan and (with --confirm) execute invites for today's accepted projects."""
    import pandas as pd

    cfg = _load_cfg()
    invite_cfg = cfg.get("invite") or {}
    if not invite_cfg.get("creator_sheets"):
        raise click.ClickException(
            "runtime.yaml invite.creator_sheets is empty — cannot map projects to creator pools."
        )

    creators_path = paths.resolve_from_root(cfg["paths"]["creators_db"])
    if not creators_path.exists():
        raise click.ClickException(
            f"Creator pool not found at {creators_path}. "
            "Put creators.xlsx there or run `tiktok init-creators-template` first."
        )

    if collection_xlsx is None:
        accepted_dir = paths.resolve_from_root(
            (cfg.get("paths") or {}).get("accepted_dir") or "data/accepted"
        )
        candidates = sorted(accepted_dir.glob("*-accepted.xlsx"))
        if not candidates:
            raise click.ClickException(
                f"No *-accepted.xlsx files in {accepted_dir}. Run `tiktok process` first."
            )
        collection_xlsx = candidates[-1]
        console.print(f"[cyan]Using latest collection: {collection_xlsx}[/cyan]")

    console.print(f"[cyan]Loading creator pool from {creators_path.name}…[/cyan]")
    try:
        pool = match.load_creator_pool(
            creators_path,
            invite_cfg["creator_sheets"],
            on_progress=lambda m: console.print(f"  [dim]{m}[/dim]"),
        )
    except FileNotFoundError as e:
        raise click.ClickException(str(e)) from e

    collection_df = pd.read_excel(collection_xlsx, engine="openpyxl", dtype=object)
    collection_rows = collection_df.to_dict(orient="records")

    history_db = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("history_db") or "data/history.sqlite"
    )

    console.print("[cyan]Planning invites (today only)…[/cyan]")
    plans = match.build_today_plans(
        collection_rows=collection_rows,
        creator_pool=pool,
        history_db=history_db,
        cfg_invite=invite_cfg,
        on_progress=lambda m: console.print(f"  [dim]{m}[/dim]"),
    )

    if not plans:
        console.print("[yellow]No projects accepted today. Nothing to invite.[/yellow]")
        return

    report_dir = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("invite_reports_dir") or "data/invite-reports"
    )
    stamp = datetime.now().strftime("%Y-%m-%d")
    report_path = report_dir / f"{stamp}-invite.xlsx"
    io_excel.write_invite_report(plans, report_path)
    console.print(f"[green]Wrote invite plan: {report_path}[/green]")

    n_quota = sum(p.quota_remaining for p in plans if p.all_picks)
    n_pool = sum(len(p.all_picks) for p in plans)
    n_skipped = sum(1 for p in plans if not p.all_picks)
    console.print(
        f"[cyan]Summary: {len(plans)} projects today, "
        f"up to {n_quota} pool-invite slots (chosen from {n_pool} ranked candidates; "
        f"random fallback fills any remaining slots), "
        f"{n_skipped} projects skipped (see 'status' column).[/cyan]"
    )

    if not confirm:
        console.print(
            "\n[yellow]Dry-run only. Open the report to review, then re-run with --confirm "
            "to actually send invites.[/yellow]"
        )
        return

    console.print(
        f"\n[bold red]ABOUT TO FILL UP TO {n_quota} INVITE SLOTS across "
        f"{len(plans) - n_skipped} PROJECTS via the live browser.[/bold red]"
    )
    try:
        input("Type Enter to proceed, or Ctrl+C to abort: ")
    except (EOFError, KeyboardInterrupt) as exc:
        raise click.Abort() from exc

    # process_invites writes history per-invite, so a mid-batch crash doesn't
    # leave already-sent invites unrecorded. Even if it raises here, the report
    # below will still reflect whatever partial state was reached.
    try:
        try:
            plans = process_invites(
                plans,
                cfg,
                history_db=history_db,
                on_progress=lambda m: console.print(f"[cyan]{m}[/cyan]"),
                on_login_ready=_wait_for_login_via_stdin,
                on_manual_step=_wait_for_manual_step,
            )
        except (ConfigError, InviteError) as e:
            raise click.ClickException(str(e)) from e
    finally:
        io_excel.write_invite_report(plans, report_path)

    counts: dict[str, int] = {}
    for p in plans:
        for s in p.creator_status.values():
            counts[s] = counts.get(s, 0) + 1
    console.print(f"\n[green]Done. Report: {report_path}[/green]")
    if counts:
        console.print(
            "[cyan]Status counts: " + ", ".join(f"{k}={v}" for k, v in counts.items()) + "[/cyan]"
        )


@cli.command("cost")
def cost_cmd() -> None:
    """Show today's LLM token cost (groups by currency)."""
    cfg = _load_cfg()
    log_path = paths.resolve_from_root(
        (cfg.get("paths") or {}).get("llm_cost_log") or "data/llm-cost.jsonl"
    )
    totals = llm_cost.total_today(log_path)
    if not totals:
        console.print("[yellow]No LLM usage logged today.[/yellow]")
        return
    console.print("[cyan]Today's LLM cost:[/cyan]")
    for currency, amount in sorted(totals.items()):
        console.print(f"  {currency}: {amount:.6f}")


@cli.command("init-db")
def init_db_cmd() -> None:
    """Create an empty assignment-history SQLite database."""
    cfg = _load_cfg()
    db_path = paths.resolve_from_root(cfg["paths"]["history_db"])
    history.init_db(db_path)
    console.print(f"[green]Initialized history DB at {db_path}[/green]")


@cli.command("init-creators-template")
def init_creators_template_cmd() -> None:
    """Write a starter creators.xlsx with the per-region sheet layout M4 expects."""
    cfg = _load_cfg()
    target = paths.resolve_from_root(cfg["paths"]["creators_db"])
    if target.exists():
        raise click.ClickException(
            f"Refusing to overwrite existing creator workbook at {target}. "
            "Delete it first if you really want to regenerate."
        )
    io_excel.write_creators_template_workbook(target)
    console.print(f"[green]Wrote creator template to {target}[/green]")
    console.print(
        "[cyan]Open it and fill rows under the relevant region sheet "
        "(达人名称 / User_id / 信用分 / 粉丝数 / 达人垂类 are the columns the tool uses).[/cyan]"
    )


if __name__ == "__main__":
    cli()
