"""CPPP (Central Public Procurement Portal) tenders from
https://eprocure.gov.in/cppp/latestactivetendersnew/cpppdata

The list is a table: S.No, e-Published Date, Bid Submission Closing Date,
Tender Opening Date, Title and Ref.No./Tender ID, Organisation Name. Each title
links to a full-view page with the tender value, EMD, dates, work description
and pre-qualification text. The tender documents themselves sit on each
organisation's NIC e-procurement site behind a captcha, so the full-view page
text is what gets extracted.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from tenders.config import Settings
from tenders.scrapers.base import FetchError, Listing, parse_portal_datetime, squash

TENDER_ID = re.compile(r"\b\d{4}_[A-Za-z0-9]+_\d+_\d+\b")
HEADER_WORDS = ("e-Published Date", "Closing Date")


def parse_cppp_listing(html: str, base_url: str) -> list[Listing]:
    soup = BeautifulSoup(html, "html.parser")
    out: list[Listing] = []
    for table in soup.find_all("table"):
        header = squash(table.get_text(" "))
        if not all(w in header for w in HEADER_WORDS):
            continue
        for row in table.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 6:
                continue
            _, published, closing, opening, title_cell, org = cells[:6]
            link = title_cell.find("a")
            if link is None:
                continue
            title = squash(link.get_text(" "))
            rest = squash(title_cell.get_text(" ").replace(link.get_text(" "), "", 1))
            tid = TENDER_ID.search(rest) or TENDER_ID.search(squash(title_cell.get_text(" ")))
            ref = squash(rest.split(tid.group(0))[0]).strip("/ ") if tid else rest.strip("/ ")
            source_id = tid.group(0) if tid else (ref or link.get("href", ""))
            out.append(Listing(
                source="cppp",
                source_id=source_id,
                title=title,
                organisation=squash(org.get_text(" ")) or None,
                published_at=parse_portal_datetime(published.get_text(" ")),
                closing_at=parse_portal_datetime(closing.get_text(" ")),
                detail_url=urljoin(base_url, link.get("href", "")),
                document_url=None,
                extra={"reference_no": ref or None, "opening_at": squash(opening.get_text(" ")) or None},
            ))
    return out


def notice_text(html: str) -> str:
    """Readable text of a full-view page, with navigation and scripts removed."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "noscript", "form"]):
        tag.decompose()
    main = soup.find(id="content") or soup.find("main") or soup.body or soup
    lines = []
    for row in main.find_all("tr"):
        cells = [squash(c.get_text(" ")) for c in row.find_all(["td", "th"])]
        cells = [c for c in cells if c]
        if cells:
            lines.append(" | ".join(cells))
        row.decompose()
    rest = [squash(t) for t in main.get_text("\n").split("\n")]
    return "\n".join(lines + [t for t in rest if t])


class CpppScraper:
    source = "cppp"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base = settings.cppp_base_url.rstrip("/")

    def list_url(self, page_no: int) -> str:
        url = f"{self.base}/cppp/latestactivetendersnew/cpppdata"
        return url if page_no == 0 else f"{url}?page={page_no}"

    def listings(self, page) -> Iterator[Listing]:
        seen: set[str] = set()
        for n in range(self.settings.cppp_max_pages):
            page.goto(self.list_url(n), wait_until="domcontentloaded")
            batch = [x for x in parse_cppp_listing(page.content(), self.base) if x.source_id not in seen]
            if not batch:
                return
            seen.update(x.source_id for x in batch)
            yield from batch
            time.sleep(self.settings.request_delay_s)

    def fetch_document(self, context, listing: Listing) -> tuple[bytes, str]:
        if not listing.detail_url:
            raise FetchError("no full-view link")
        page = context.new_page()
        try:
            resp = page.goto(listing.detail_url, wait_until="domcontentloaded")
            if resp is not None and not resp.ok:
                raise FetchError(f"HTTP {resp.status} for {listing.detail_url}")
            text = notice_text(page.content())
        finally:
            page.close()
        if len(text) < 200:
            raise FetchError(f"full-view page had almost no text ({len(text)} chars)")
        time.sleep(self.settings.request_delay_s)
        return text.encode("utf-8"), "text"
