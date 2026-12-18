"""The Playwright flow against local stand-in pages (see fixtures/README.md)."""

import os

import pytest
from sqlalchemy import select

from tenders.db import Tender
from tenders.pipeline import scrape_source
from tenders.scrapers.base import browser_context
from tenders.storage import LocalStore

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module", autouse=True)
def chromium_available():
    from playwright.sync_api import Error, sync_playwright

    path = os.environ.get("BROWSER_EXECUTABLE_PATH") or None
    try:
        with sync_playwright() as p:
            p.chromium.launch(executable_path=path).close()
    except Error as e:
        pytest.skip(f"Chromium not available ({str(e).splitlines()[0]}); run `playwright install chromium`")


def test_gem_scrape_paginates_and_downloads(portal_settings, sessions, tmp_path):
    stats = scrape_source("gem", portal_settings, sessions, LocalStore(tmp_path))
    assert (stats.listed, stats.new, stats.fetch_failed) == (4, 4, 1)
    with sessions() as s:
        rows = {t.source_id: t for t in s.scalars(select(Tender))}
    assert set(rows) == {"GEM/2026/B/0000001", "GEM/2026/B/0000002", "GEM/2026/R/0000003", "GEM/2026/B/0000004"}
    assert rows["GEM/2026/B/0000001"].status == "fetched"
    assert (tmp_path / "gem").exists()
    assert rows["GEM/2026/B/0000002"].status == "new"  # got an HTML page instead of the PDF
    assert "did not return a PDF" in rows["GEM/2026/B/0000002"].error
    assert sorted(stats.fetched_ids) == sorted(rows[k].id for k in rows if rows[k].status == "fetched")


def test_gem_respects_page_limit(portal_settings, sessions, tmp_path):
    settings = portal_settings.model_copy(update={"gem_max_pages": 1})
    stats = scrape_source("gem", settings, sessions, LocalStore(tmp_path), fetch_limit=0)
    assert stats.listed == 2


def test_cppp_scrape_reads_notice_pages(portal_settings, sessions, tmp_path):
    stats = scrape_source("cppp", portal_settings, sessions, LocalStore(tmp_path))
    assert (stats.listed, stats.new, len(stats.fetched_ids), stats.fetch_failed) == (3, 3, 3, 0)
    with sessions() as s:
        t = s.scalar(select(Tender).where(Tender.source_id == "2026_EXD_100001_1"))
    assert t.document_kind == "text"
    text = open(t.document_ref, encoding="utf-8").read()
    assert "Tender Value in ₹ | 18,40,000" in text


def test_browser_context_settings(portal_settings, portal_url):
    with browser_context(portal_settings) as context:
        page = context.new_page()
        page.goto(f"{portal_url}/all-bids")
        assert "Mozilla/5.0" in page.evaluate("navigator.userAgent")
        assert "HeadlessChrome" not in page.evaluate("navigator.userAgent")
