from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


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
    # The REAL detail-page URL captured by navigating into the project from
    # cooperation tab. URL path uses a different ID than project_id (TikTok
    # has separate inquiry/campaign IDs); only navigation reveals the true URL.
    # Empty when captured by recover-cooperation w/o navigation.
    project_url: str = ""
    labels: dict[str, str] = field(default_factory=dict)
    error: str = ""
