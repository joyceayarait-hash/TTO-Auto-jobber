from __future__ import annotations

from pathlib import Path

import pandas as pd

from .models import Creator

CREATOR_COLUMNS = [
    "creator_id",
    "handle",
    "display_name",
    "category",
    "region",
    "active",
    "notes",
]

_TRUTHY = {"y", "yes", "true", "1"}
_FALSY = {"n", "no", "false", "0", ""}


def _to_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in _TRUTHY:
        return True
    if text in _FALSY:
        return False
    raise ValueError(f"Cannot interpret active flag: {value!r}")


def load_creators(path: Path) -> list[Creator]:
    df = pd.read_excel(path, engine="openpyxl", dtype=object)
    missing = [c for c in CREATOR_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            f"Creator workbook {path} is missing columns: {missing}. "
            f"Expected: {CREATOR_COLUMNS}"
        )
    creators: list[Creator] = []
    for row in df.to_dict(orient="records"):
        creators.append(
            Creator(
                creator_id=str(row["creator_id"]).strip(),
                handle=str(row["handle"]).strip(),
                display_name=str(row["display_name"]).strip(),
                category=str(row["category"]).strip(),
                region=str(row["region"]).strip(),
                active=_to_bool(row["active"]),
                notes="" if pd.isna(row["notes"]) else str(row["notes"]).strip(),
            )
        )
    return creators


def creators_template_dataframe() -> pd.DataFrame:
    sample = [
        {
            "creator_id": "c001",
            "handle": "example_gamer",
            "display_name": "Example Gamer",
            "category": "game",
            "region": "US",
            "active": "Y",
            "notes": "sample row — delete before real use",
        },
        {
            "creator_id": "c002",
            "handle": "example_lifestyle",
            "display_name": "Example Lifestyle",
            "category": "lifestyle",
            "region": "JP",
            "active": "Y",
            "notes": "",
        },
    ]
    return pd.DataFrame(sample, columns=CREATOR_COLUMNS)
