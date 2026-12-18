from datetime import datetime

from tenders.scrapers.base import IST, parse_portal_datetime
from tenders.scrapers.cppp import notice_text, parse_cppp_listing
from tenders.scrapers.gem import parse_gem_listing

from .conftest import FIXTURES


def test_gem_cards():
    items = parse_gem_listing((FIXTURES / "gem_all_bids_1.html").read_text(), "https://bidplus.gem.gov.in")
    assert [i.source_id for i in items] == ["GEM/2026/B/0000001", "GEM/2026/B/0000002"]
    first = items[0]
    assert first.title == "Desktop Computers (Q2), Line Interactive UPS"  # full text, not the truncated label
    assert first.organisation == "Ministry of Sample Affairs / Department of Example Services"
    assert first.published_at == datetime(2026, 12, 15, 10, 5, tzinfo=IST)
    assert first.closing_at == datetime(2027, 1, 5, 15, 0, tzinfo=IST)
    assert first.document_url == "https://bidplus.gem.gov.in/showbidDocument/9000001"
    assert first.extra == {"quantity": "40", "kind": "bid"}


def test_gem_reverse_auction_marked():
    items = parse_gem_listing((FIXTURES / "gem_all_bids_2.html").read_text(), "https://x")
    assert items[0].source_id == "GEM/2026/R/0000003"
    assert items[0].extra["kind"] == "RA"


def test_gem_page_without_bids():
    assert parse_gem_listing("<html><body><p>No bids</p></body></html>", "https://x") == []


def test_cppp_table():
    items = parse_cppp_listing((FIXTURES / "cppp_list_0.html").read_text(), "https://eprocure.gov.in")
    assert [i.source_id for i in items] == ["2026_EXD_100001_1", "2026_SMP_100002_1"]
    t = items[0]
    assert t.title == "Annual maintenance of lifts at Example Bhawan"
    assert t.organisation == "Example Directorate of Estates"
    assert t.extra["reference_no"] == "EX/AMC/2026-27/14"
    assert t.published_at == datetime(2026, 12, 15, 18, 0, tzinfo=IST)
    assert t.closing_at == datetime(2027, 1, 6, 15, 0, tzinfo=IST)
    assert t.detail_url == "https://eprocure.gov.in/cppp/tendersfullview/QUJDMDAx"


def test_cppp_empty_table():
    assert parse_cppp_listing((FIXTURES / "cppp_list_2.html").read_text(), "https://x") == []


def test_notice_text_keeps_fields_drops_chrome():
    text = notice_text((FIXTURES / "cppp_detail.html").read_text())
    assert "Tender Value in ₹ | 18,40,000 | EMD Amount in ₹ | 36,800" in text
    assert "Pre Qualification | Average annual turnover of Rs. 10 lakh" in text
    assert "tracking" not in text and "Contact" not in text and "Designed and hosted" not in text


def test_portal_dates():
    assert parse_portal_datetime("05-01-2027 3:00 PM") == datetime(2027, 1, 5, 15, 0, tzinfo=IST)
    assert parse_portal_datetime("18-Dec-2026  05:00 PM") == datetime(2026, 12, 18, 17, 0, tzinfo=IST)
    assert parse_portal_datetime("05-01-2027 15:00:00") == datetime(2027, 1, 5, 15, 0, tzinfo=IST)
    assert parse_portal_datetime("soon") is None
    assert parse_portal_datetime(None) is None
