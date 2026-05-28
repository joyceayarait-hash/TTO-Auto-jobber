from __future__ import annotations

from pathlib import Path

import click
from rich.console import Console

from . import history, io_excel, paths
from .config import ConfigError, load_runtime_config
from .scrape import ScrapeError, scrape_pending

console = Console()


def _load_cfg() -> dict:
    try:
        return load_runtime_config()
    except ConfigError as e:
        raise click.ClickException(str(e)) from e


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
    cfg = _load_cfg()
    try:
        out = scrape_pending(
            cfg,
            limit=limit,
            on_progress=lambda msg: console.print(f"[cyan]{msg}[/cyan]"),
            on_login_ready=_wait_for_login_via_stdin,
            skip_enrich=skip_llm,
        )
    except (ConfigError, ScrapeError) as e:
        raise click.ClickException(str(e)) from e
    console.print(f"[green]Wrote {out}[/green]")


@cli.command()
@click.argument("review_a", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def match(review_a: Path) -> None:
    """[M2] Read reviewed sheet A and emit review sheet B with creator matches."""
    console.print(f"[yellow]match: not implemented yet (M2). Would read {review_a}[/yellow]")


@cli.command()
@click.argument("review_b", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def invite(review_b: Path) -> None:
    """[M3] Read reviewed sheet B and send invites via TikTok One."""
    console.print(f"[yellow]invite: not implemented yet (M3). Would read {review_b}[/yellow]")


@cli.command("init-db")
def init_db_cmd() -> None:
    """Create an empty assignment-history SQLite database."""
    cfg = _load_cfg()
    db_path = paths.resolve_from_root(cfg["paths"]["history_db"])
    history.init_db(db_path)
    console.print(f"[green]Initialized history DB at {db_path}[/green]")


@cli.command("init-creators-template")
def init_creators_template_cmd() -> None:
    """Write a starter creators.xlsx with the expected columns and two sample rows."""
    cfg = _load_cfg()
    target = paths.resolve_from_root(cfg["paths"]["creators_db"])
    if target.exists():
        raise click.ClickException(
            f"Refusing to overwrite existing creator workbook at {target}. "
            "Delete it first if you really want to regenerate."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    df = io_excel.creators_template_dataframe()
    df.to_excel(target, index=False, engine="openpyxl")
    console.print(f"[green]Wrote creator template to {target}[/green]")


if __name__ == "__main__":
    cli()
