"""Scrape → store → extract.

scrape_source()   list today's tenders on a portal, add the new ones to Postgres,
                  download their documents (GeM bid PDFs, CPPP notice text)
extract_tender()  run structured extraction on one tender's document and store it
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from tenders.db import Extraction, Tender, find_tender, get_tender
from tenders.extraction import ExtractionError, typed_columns
from tenders.remote import DocumentExtractor
from tenders.scrapers import SCRAPERS, Listing
from tenders.scrapers.base import FetchError, browser_context
from tenders.storage import DocumentStore

log = logging.getLogger(__name__)


@dataclass
class ScrapeStats:
    source: str
    listed: int = 0
    new: int = 0
    fetched_ids: list[int] = field(default_factory=list)
    fetch_failed: int = 0


def upsert_listings(session: Session, listings: Iterable[Listing]) -> tuple[int, int]:
    """Insert new tenders and refresh listing data on known ones. Returns (listed, new)."""
    listed = new = 0
    for item in listings:
        listed += 1
        tender = find_tender(session, item.source, item.source_id)
        if tender is None:
            tender = Tender(source=item.source, source_id=item.source_id, status="new")
            session.add(tender)
            new += 1
        tender.title = item.title
        tender.organisation = item.organisation
        tender.published_at = item.published_at or tender.published_at
        tender.closing_at = item.closing_at or tender.closing_at  # corrigenda move this
        tender.detail_url = item.detail_url
        tender.document_url = item.document_url or tender.document_url
        tender.listing = {**(tender.listing or {}), **{k: v for k, v in item.extra.items() if v is not None}}
    session.commit()
    return listed, new


def fetch_documents(session: Session, scraper, context, store: DocumentStore, source: str, limit: int | None = None) -> tuple[list[int], int]:
    """Download documents for tenders that don't have one yet."""
    q = select(Tender).where(Tender.source == source, Tender.status == "new").order_by(Tender.id)
    if limit is not None:
        q = q.limit(limit)
    fetched, failed = [], 0
    for tender in session.scalars(q):
        listing = Listing(tender.source, tender.source_id, tender.title, detail_url=tender.detail_url, document_url=tender.document_url)
        try:
            data, kind = scraper.fetch_document(context, listing)
        except FetchError as e:
            tender.error = str(e)
            failed += 1
            log.warning("%s: %s", tender.key, e)
        else:
            ref, sha = store.put(source, data, ".pdf" if kind == "pdf" else ".txt")
            tender.document_ref, tender.document_sha256, tender.document_kind = ref, sha, kind
            tender.status, tender.error = "fetched", None
            fetched.append(tender.id)
        session.commit()
    return fetched, failed


def scrape_source(
    source: str,
    settings,
    sessions: sessionmaker[Session],
    store: DocumentStore,
    open_context: Callable = browser_context,
    fetch_limit: int | None = None,
) -> ScrapeStats:
    scraper = SCRAPERS[source](settings)
    stats = ScrapeStats(source)
    with open_context(settings) as context, sessions() as session:
        page = context.new_page()
        stats.listed, stats.new = upsert_listings(session, scraper.listings(page))
        page.close()
        stats.fetched_ids, stats.fetch_failed = fetch_documents(session, scraper, context, store, source, fetch_limit)
    log.info("%s: %d listed, %d new, %d documents fetched, %d failed", source, stats.listed, stats.new,
             len(stats.fetched_ids), stats.fetch_failed)
    return stats


def extract_tender(tender_id: int, sessions: sessionmaker[Session], extractor: DocumentExtractor) -> Extraction | None:
    with sessions() as session:
        tender = get_tender(session, tender_id)
        if not tender.document_ref:
            raise ValueError(f"{tender.key} has no document yet")
        try:
            result = extractor.extract_ref(tender.document_ref, tender.document_kind or "pdf", tender.source, tender.title)
        except ExtractionError as e:
            tender.status, tender.error = "failed", str(e)
            session.commit()
            log.warning("%s: extraction failed: %s", tender.key, e)
            return None
        row = Extraction(
            tender_id=tender.id,
            model=result.model,
            input_kind=result.input_kind,
            input_chars=result.input_chars,
            pages=result.pages,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            fields=result.fields.model_dump(),
            created_at=datetime.now(timezone.utc),
            **typed_columns(result.fields),
        )
        session.add(row)
        tender.status, tender.error = "extracted", None
        session.commit()
        return row
