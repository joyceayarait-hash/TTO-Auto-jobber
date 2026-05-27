from __future__ import annotations

from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def project_root() -> Path:
    return _PROJECT_ROOT


def config_path(*parts: str) -> Path:
    return _PROJECT_ROOT / "config" / Path(*parts)


def data_path(*parts: str) -> Path:
    return _PROJECT_ROOT / "data" / Path(*parts)


def resolve_from_root(relative: str | Path) -> Path:
    p = Path(relative)
    return p if p.is_absolute() else _PROJECT_ROOT / p
