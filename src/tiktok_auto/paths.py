from __future__ import annotations

import sys
from pathlib import Path


def _compute_root() -> Path:
    """Project root.

    - Dev: three levels up from this file (repo root).
    - Frozen (PyInstaller): the directory containing the executable.
      config/ and data/ live NEXT TO the exe so users can edit/back them up
      and upgrades (replacing the exe folder's _internal) don't touch them.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent.parent


_PROJECT_ROOT = _compute_root()


def project_root() -> Path:
    return _PROJECT_ROOT


def config_path(*parts: str) -> Path:
    return _PROJECT_ROOT / "config" / Path(*parts)


def data_path(*parts: str) -> Path:
    return _PROJECT_ROOT / "data" / Path(*parts)


def resolve_from_root(relative: str | Path) -> Path:
    p = Path(relative)
    return p if p.is_absolute() else _PROJECT_ROOT / p
