"""GeM (Government e-Marketplace) bids from https://bidplus.gem.gov.in/all-bids.

The list page renders one card per bid with the bid number linked to its bid
document (/showbidDocument/<id>, a PDF), the items, quantity, ministry and
department, and start/end dates. Parsing goes by the visible labels and the
document links rather than CSS classes, which change more often.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from tenders.config import Settings
from tenders.scrapers.base import FetchError, Listing, parse_portal_datetime, squash

BID_NO = re.compile(r"GEM/\d{4}/[A-Z]/\d+")
DOC_LINK = "a[href*='showbidDocument']"
_DATE = r"(\d{2}-\d{2}-\d{4}\s+\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AP]M)?)"


def _card_for(anchor: Tag) -> Tag | None:
    """Smallest ancestor that holds this bid's whole card (it has the End Date label)."""
    node = anchor.parent
    while node is not None and node.name not in ("body", "html"):
        if "End Date" in node.get_text(" "):
            return node
        node = node.parent
    return None


def _field(text: str, label: str, stop: str, joiner: str = " ") -> str | None:
    m = re.search(rf"{label}\s*:?\s*(.+?)\s*(?:{stop}|$)", text, re.S | re.I)
    if not m:
        return None
    lines = [squash(x) for x in m.group(1).split("\n")]
    return joiner.join(x for x in lines if x) or None


def parse_gem_listing(html: str, base_url: str) -> list[Listing]:
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, Listing] = {}
    for a in soup.select(DOC_LINK):
        m = BID_NO.search(a.get_text(" ")) or BID_NO.search(a.parent.get_text(" ") if a.parent else "")
        if not m:
            continue
        bid_no = m.group(0)
        card = _card_for(a)
        if card is None or bid_no in out:
            continue
        text = card.get_text("\n")
        items_link = card.find("a", attrs={"data-content": True}) or None
        items = (items_link.get("data-content") if items_link else None) or _field(text, "Items", r"Quantity\s*:")
        quantity = _field(text, "Quantity", r"Department Name|Start Date|End Date")
        department = _field(text, "Department Name And Address", r"Start Date|End Date", joiner=" / ")
        start = re.search(rf"Start Date\s*:?\s*{_DATE}", text, re.I)
        end = re.search(rf"End Date\s*:?\s*{_DATE}", text, re.I)
        out[bid_no] = Listing(
            source="gem",
            source_id=bid_no,
            title=squash(items) or bid_no,
            organisation=department,
            published_at=parse_portal_datetime(start.group(1)) if start else None,
            closing_at=parse_portal_datetime(end.group(1)) if end else None,
            detail_url=urljoin(base_url, a["href"]),
            document_url=urljoin(base_url, a["href"]),
            extra={"quantity": quantity, "kind": "RA" if "/R/" in bid_no else "bid"},
        )
    return list(out.values())


class GemScraper:
    source = "gem"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base = settings.gem_base_url.rstrip("/")

    def listings(self, page) -> Iterator[Listing]:
        page.goto(f"{self.base}/all-bids", wait_until="domcontentloaded")
        for _ in range(self.settings.gem_max_pages):
            page.wait_for_selector(DOC_LINK)
            batch = parse_gem_listing(page.content(), self.base)
            yield from batch
            nxt = page.locator("a:has-text('Next'), a.next, li.next > a").first
            if not batch or nxt.count() == 0 or "disabled" in (nxt.get_attribute("class") or ""):
                return
            first = batch[0].source_id
            nxt.click()
            page.wait_for_load_state("domcontentloaded")
            # The list is replaced in place (AJAX) or by a new page; either way wait
            # until the first bid on the page is a different one.
            page.wait_for_function(
                "prev => { const a = document.querySelector(\"a[href*='showbidDocument']\");"
                " return a && !a.textContent.includes(prev); }",
                arg=first,
            )
            time.sleep(self.settings.request_delay_s)

    def fetch_document(self, context, listing: Listing) -> tuple[bytes, str]:
        resp = context.request.get(listing.document_url, timeout=90_000)
        if not resp.ok:
            raise FetchError(f"HTTP {resp.status} for {listing.document_url}")
        body = resp.body()
        if not body.startswith(b"%PDF"):
            raise FetchError(f"{listing.document_url} did not return a PDF ({resp.headers.get('content-type')})")
        time.sleep(self.settings.request_delay_s)
        return body, "pdf"
