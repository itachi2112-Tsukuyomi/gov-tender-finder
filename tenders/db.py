"""PostgreSQL schema (SQLAlchemy 2.0).

tenders       one row per bid/tender, unique on (source, source_id)
extractions   one row per extraction run; the newest one per tender is current
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, select,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Tender(Base):
    __tablename__ = "tenders"
    __table_args__ = (UniqueConstraint("source", "source_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(8))  # gem | cppp
    source_id: Mapped[str] = mapped_column(String(128))  # GeM bid number / CPPP tender id
    title: Mapped[str] = mapped_column(Text)
    organisation: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)  # as listed
    detail_url: Mapped[str | None] = mapped_column(Text)
    document_url: Mapped[str | None] = mapped_column(Text)
    document_ref: Mapped[str | None] = mapped_column(Text)  # local path or s3://bucket/key
    document_kind: Mapped[str | None] = mapped_column(String(8))  # pdf | text
    document_sha256: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)  # new|fetched|extracted|failed
    error: Mapped[str | None] = mapped_column(Text)
    listing: Mapped[dict] = mapped_column(JSONType, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    extractions: Mapped[list[Extraction]] = relationship(
        back_populates="tender", order_by="Extraction.id", cascade="all, delete-orphan"
    )

    @property
    def key(self) -> str:
        return f"{self.source}:{self.source_id}"

    @property
    def latest(self) -> Extraction | None:
        return self.extractions[-1] if self.extractions else None


class Extraction(Base):
    __tablename__ = "extractions"

    id: Mapped[int] = mapped_column(primary_key=True)
    tender_id: Mapped[int] = mapped_column(ForeignKey("tenders.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    model: Mapped[str] = mapped_column(String(64))
    input_kind: Mapped[str] = mapped_column(String(8))  # text | pdf
    input_chars: Mapped[int | None] = mapped_column(Integer)
    pages: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    fields: Mapped[dict] = mapped_column(JSONType)

    # Typed copies of the fields people filter on.
    bid_end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    estimated_value_inr: Mapped[float | None] = mapped_column(Float, index=True)
    emd_amount_inr: Mapped[float | None] = mapped_column(Float)
    min_turnover_inr: Mapped[float | None] = mapped_column(Float)
    min_experience_years: Mapped[int | None] = mapped_column(Integer)
    mse_exemption: Mapped[bool | None] = mapped_column(Boolean)
    startup_exemption: Mapped[bool | None] = mapped_column(Boolean)

    tender: Mapped[Tender] = relationship(back_populates="extractions")


def make_sessionmaker(url: str) -> sessionmaker[Session]:
    engine = create_engine(url, pool_pre_ping=True)
    return sessionmaker(engine, expire_on_commit=False)


def init_db(url: str) -> None:
    Base.metadata.create_all(create_engine(url))


def get_tender(session: Session, tender_id: int) -> Tender:
    tender = session.get(Tender, tender_id)
    if tender is None:
        raise LookupError(f"tender {tender_id} not found")
    return tender


def find_tender(session: Session, source: str, source_id: str) -> Tender | None:
    return session.scalar(select(Tender).where(Tender.source == source, Tender.source_id == source_id))


if __name__ == "__main__":
    from tenders.config import get_settings

    init_db(get_settings().database_url)
    print("Tables created.")
