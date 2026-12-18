from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from tenders.config import Settings

IST = ZoneInfo("Asia/Kolkata")
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


class FetchError(Exception):
    pass


@dataclass
class Listing:
    source: str
    source_id: str
    title: str
    organisation: str | None = None
    published_at: datetime | None = None
    closing_at: datetime | None = None
    detail_url: str | None = None
    document_url: str | None = None
    extra: dict = field(default_factory=dict)


class Scraper(Protocol):
    source: str

    def listings(self, page) -> Iterator[Listing]:
        """Yield listings from the portal's public list pages."""

    def fetch_document(self, context, listing: Listing) -> tuple[bytes, str]:
        """Return (bytes, kind) where kind is "pdf" or "text"."""


_DATE_FORMATS = (
    "%d-%m-%Y %I:%M %p",
    "%d-%m-%Y %I:%M:%S %p",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d-%b-%Y %I:%M %p",
    "%d-%b-%Y %H:%M",
    "%d-%m-%Y",
    "%d-%b-%Y",
)


def parse_portal_datetime(text: str | None) -> datetime | None:
    """Portal dates are IST and day first: '26-12-2025 11:00 AM', '18-Dec-2025 05:00 PM'."""
    if not text:
        return None
    text = re.sub(r"\s+", " ", text).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def squash(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


@contextmanager
def browser_context(settings: Settings):
    """A headless Chromium context with a normal desktop user agent."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        kwargs = {"headless": settings.headless}
        if settings.browser_executable_path:
            kwargs["executable_path"] = settings.browser_executable_path
        browser = p.chromium.launch(**kwargs)
        context = browser.new_context(user_agent=USER_AGENT, locale="en-IN", timezone_id=settings.timezone)
        context.set_default_timeout(45_000)
        try:
            yield context
        finally:
            context.close()
            browser.close()
