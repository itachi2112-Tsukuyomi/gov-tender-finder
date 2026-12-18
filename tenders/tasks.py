"""Celery app: daily scraping (beat) and extraction workers.

    celery -A tenders.tasks worker --loglevel=info --concurrency=4
    celery -A tenders.tasks beat --loglevel=info

Schedule (IST): GeM at 06:10, CPPP at 06:40, and a sweep at 12:10 that
re-queues documents fetched but not yet extracted (e.g. after an outage).
"""

from __future__ import annotations

from dataclasses import asdict
from functools import lru_cache

import anthropic
from celery import Celery
from celery.schedules import crontab
from sqlalchemy import select

from tenders.config import get_settings
from tenders.db import Tender, make_sessionmaker
from tenders.extraction import Extractor
from tenders.pipeline import extract_tender, scrape_source
from tenders.remote import LambdaDocumentExtractor, LocalDocumentExtractor
from tenders.storage import make_store

settings = get_settings()
app = Celery("tenders", broker=settings.redis_url, backend=settings.redis_url)
app.conf.update(
    timezone=settings.timezone,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    result_expires=86400,
    beat_schedule={
        "scrape-gem-daily": {"task": "tenders.tasks.scrape", "schedule": crontab(hour=6, minute=10), "args": ("gem",)},
        "scrape-cppp-daily": {"task": "tenders.tasks.scrape", "schedule": crontab(hour=6, minute=40), "args": ("cppp",)},
        "extract-pending-daily": {"task": "tenders.tasks.extract_pending", "schedule": crontab(hour=12, minute=10)},
    },
)

RETRYABLE = (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.InternalServerError)


@lru_cache
def _sessions():
    return make_sessionmaker(settings.database_url)


@lru_cache
def _extractor():
    if settings.extractor == "lambda":
        return LambdaDocumentExtractor(settings.lambda_function_name, settings.aws_region)
    return LocalDocumentExtractor(make_store(settings), Extractor(anthropic.Anthropic(), settings))


@app.task(bind=True, max_retries=2, default_retry_delay=900)
def scrape(self, source: str) -> dict:
    try:
        stats = scrape_source(source, settings, _sessions(), make_store(settings))
    except Exception as e:  # portal down, layout change mid-run: try again later
        raise self.retry(exc=e)
    for tender_id in stats.fetched_ids:
        extract.delay(tender_id)
    return asdict(stats)


@app.task(bind=True, max_retries=4, default_retry_delay=120, rate_limit="40/m")
def extract(self, tender_id: int) -> dict | None:
    try:
        row = extract_tender(tender_id, _sessions(), _extractor())
    except RETRYABLE as e:
        raise self.retry(exc=e)
    return None if row is None else {"tender_id": tender_id, "extraction_id": row.id}


@app.task
def extract_pending() -> int:
    with _sessions()() as session:
        ids = list(session.scalars(select(Tender.id).where(Tender.status == "fetched")))
    for tender_id in ids:
        extract.delay(tender_id)
    return len(ids)
