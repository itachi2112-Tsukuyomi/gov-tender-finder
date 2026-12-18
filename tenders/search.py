"""Find open tenders a bidder qualifies for, using the extracted fields."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from tenders.db import Extraction, Tender


@dataclass
class Filters:
    keyword: str | None = None
    source: str | None = None
    closing_after: datetime | None = None
    min_value: float | None = None
    max_value: float | None = None
    my_turnover: float | None = None  # bidder's average annual turnover, rupees
    my_experience: int | None = None  # bidder's years of experience
    mse: bool = False  # bidder is a registered MSE
    startup: bool = False  # bidder is a DPIIT-recognised startup
    limit: int = 50


def search(session: Session, f: Filters) -> list[tuple[Tender, Extraction]]:
    latest = select(func.max(Extraction.id).label("id")).group_by(Extraction.tender_id).subquery()
    q = (
        select(Tender, Extraction)
        .join(Extraction, Extraction.tender_id == Tender.id)
        .join(latest, latest.c.id == Extraction.id)
    )
    deadline = func.coalesce(Extraction.bid_end_at, Tender.closing_at)
    if f.keyword:
        like = f"%{f.keyword}%"
        q = q.where(or_(Tender.title.ilike(like), Tender.organisation.ilike(like)))
    if f.source:
        q = q.where(Tender.source == f.source)
    if f.closing_after:
        q = q.where(deadline >= f.closing_after)
    if f.min_value is not None:
        q = q.where(Extraction.estimated_value_inr >= f.min_value)
    if f.max_value is not None:
        q = q.where(Extraction.estimated_value_inr <= f.max_value)

    exempt = []
    if f.mse:
        exempt.append(Extraction.mse_exemption.is_(True))
    if f.startup:
        exempt.append(Extraction.startup_exemption.is_(True))
    if f.my_turnover is not None:
        q = q.where(or_(Extraction.min_turnover_inr.is_(None), Extraction.min_turnover_inr <= f.my_turnover, *exempt))
    if f.my_experience is not None:
        q = q.where(or_(Extraction.min_experience_years.is_(None), Extraction.min_experience_years <= f.my_experience, *exempt))
    return [tuple(r) for r in session.execute(q.order_by(deadline.asc(), Tender.id).limit(f.limit)).all()]


def fmt_inr(v: float | None) -> str:
    if v is None:
        return "-"
    if v >= 1e7:
        return f"₹{v / 1e7:.2f} Cr"
    if v >= 1e5:
        return f"₹{v / 1e5:.2f} L"
    return f"₹{v:,.0f}"
