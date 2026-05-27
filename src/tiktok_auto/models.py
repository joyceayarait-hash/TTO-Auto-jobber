from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Order:
    order_id: str
    project_id: str
    title: str
    brand: str
    description: str
    region: str
    category: str
    required_creators: int
    raw: dict[str, object] = field(default_factory=dict)


@dataclass
class Creator:
    creator_id: str
    handle: str
    display_name: str
    category: str
    region: str
    active: bool
    notes: str = ""


@dataclass
class Assignment:
    project_id: str
    creator_id: str
    assigned_at: datetime
    order_id: str
    status: str
