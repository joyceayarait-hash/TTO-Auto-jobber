from __future__ import annotations

from pathlib import Path

import click
import yaml
from rich.console import Console

from . import history, io_excel

CONFIG_DIR = Path("config")
RUNTIME_CONFIG = CONFIG_DIR / "runtime.yaml"

console = Console()


def load_runtime_config() -> dict:
    if not RUNTIME_CONFIG.exists():
        raise click.ClickException(
            f"Runtime config not found at {RUNTIME_CONFIG.resolve()}. "
            "Run this command from the project root."
        )
    with RUNTIME_CONFIG.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def resolve_path(relative: str) -> Path:
    return Path.cwd() / relative


@click.group()
@click.version_option()
def cli() -> None:
    """TikTok One semi-automated order processing pipeline."""


@cli.command()
def scrape() -> None:
    """[M1] Scrape orders from TikTok One and emit review sheet A."""
    console.print("[yellow]scrape: not implemented yet (M1)[/yellow]")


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
    cfg = load_runtime_config()
    db_path = resolve_path(cfg["paths"]["history_db"])
    history.init_db(db_path)
    console.print(f"[green]Initialized history DB at {db_path}[/green]")


@cli.command("init-creators-template")
def init_creators_template_cmd() -> None:
    """Write a starter creators.xlsx with the expected columns and two sample rows."""
    cfg = load_runtime_config()
    target = resolve_path(cfg["paths"]["creators_db"])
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
