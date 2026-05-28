from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Order:
    order_id: str
    project_id: str | None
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
    project_name: str
    accepted_at: datetime
    status: str
    project_id: str | None = None
    creator_id: str | None = None
    order_id: str | None = None


@dataclass
class ReviewedOrder:
    project_name: str
    brand: str
    decision: str  # "accept" | "reject" | "skip"
    notes: str = ""
    raw: dict[str, object] = field(default_factory=dict)

    @property
    def accept(self) -> bool:
        return self.decision == "accept"


@dataclass
class AcceptResult:
    reviewed: ReviewedOrder
    # accepted | rejected | failed | not_found | matched | unmatched | matched_no_detail
    status: str
    accepted_at: datetime | None = None
    project_id: str | None = None
    # TikTok One URL region slug like "us_ttp" / "jp_ttp" — parsed from the
    # cooperation tab project link. Empty if scrape couldn't find it.
    region: str = ""
    labels: dict[str, str] = field(default_factory=dict)
    error: str = ""
