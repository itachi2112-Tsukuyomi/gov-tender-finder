from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from tenders.db import Extraction, Tender
from tenders.extraction import IST, ExtractionError, Extractor, TenderFields
from tenders.pipeline import extract_tender, fetch_documents, upsert_listings
from tenders.remote import LocalDocumentExtractor
from tenders.scrapers.base import FetchError, Listing
from tenders.search import Filters, fmt_inr, search
from tenders.storage import LocalStore

from .conftest import SAMPLE_FIELDS, SAMPLE_PDF, FakeClaude


def listing(n: int, closing=datetime(2027, 1, 5, 15, 0, tzinfo=IST), **kw) -> Listing:
    return Listing("gem", f"GEM/2026/B/{n:07d}", f"Item {n}", "Ministry of Sample Affairs", closing_at=closing,
                   document_url=f"https://x/showbidDocument/{n}", extra={"quantity": "5"}, **kw)


def test_upsert_is_idempotent_and_refreshes(sessions):
    with sessions() as s:
        assert upsert_listings(s, [listing(1), listing(2)]) == (2, 2)
        later = datetime(2027, 1, 12, 15, 0, tzinfo=IST)  # corrigendum: deadline extended
        assert upsert_listings(s, [listing(1, closing=later), listing(3)]) == (2, 1)
        rows = s.scalars(select(Tender).order_by(Tender.source_id)).all()
        assert [t.source_id for t in rows] == ["GEM/2026/B/0000001", "GEM/2026/B/0000002", "GEM/2026/B/0000003"]
        assert rows[0].closing_at == later
        assert rows[0].listing == {"quantity": "5"}


class FakeScraper:
    def fetch_document(self, context, item):
        if item.source_id.endswith("2"):
            raise FetchError("did not return a PDF")
        return SAMPLE_PDF.read_bytes(), "pdf"


def test_fetch_documents(sessions, tmp_path):
    store = LocalStore(tmp_path)
    with sessions() as s:
        upsert_listings(s, [listing(1), listing(2), listing(3)])
        fetched, failed = fetch_documents(s, FakeScraper(), None, store, "gem")
        assert failed == 1 and len(fetched) == 2
        t1, t2, t3 = s.scalars(select(Tender).order_by(Tender.source_id)).all()
        assert t1.status == "fetched" and t1.document_kind == "pdf"
        assert t1.document_ref == t3.document_ref  # same bytes, stored once
        assert t2.status == "new" and "PDF" in t2.error
        # A second run only retries what's still missing.
        assert fetch_documents(s, FakeScraper(), None, store, "gem") == ([], 1)


def _fetched_tender(sessions, store, n=1) -> int:
    with sessions() as s:
        upsert_listings(s, [listing(n)])
        (tid,), _ = fetch_documents(s, FakeScraper(), None, store, "gem")
    return tid


def test_extract_tender_stores_fields(sessions, settings, tmp_path):
    store = LocalStore(tmp_path)
    tid = _fetched_tender(sessions, store)
    worker = LocalDocumentExtractor(store, Extractor(FakeClaude(SAMPLE_FIELDS), settings))
    row = extract_tender(tid, sessions, worker)
    with sessions() as s:
        t = s.get(Tender, tid)
        assert t.status == "extracted"
        x = t.latest
        assert x.id == row.id and x.model == "claude-opus-5-5" and x.input_kind == "text" and x.pages == 2
        assert x.bid_end_at == datetime(2027, 1, 5, 15, 0, tzinfo=IST)
        assert (x.estimated_value_inr, x.emd_amount_inr, x.min_turnover_inr) == (4_800_000, 96_000, 3_000_000)
        assert x.fields["eligibility"]["required_documents"][0] == "Experience Criteria"


def test_extract_failure_marks_tender(sessions, settings, tmp_path):
    store = LocalStore(tmp_path)
    tid = _fetched_tender(sessions, store)

    class Failing:
        def extract_ref(self, *a):
            raise ExtractionError("request declined")

    assert extract_tender(tid, sessions, Failing()) is None
    with sessions() as s:
        t = s.get(Tender, tid)
        assert t.status == "failed" and t.error == "request declined" and t.extractions == []


def _add(s, n, **fields):
    data = {**SAMPLE_FIELDS, **{k: v for k, v in fields.items() if k != "eligibility"}}
    data["eligibility"] = {**SAMPLE_FIELDS["eligibility"], **fields.get("eligibility", {})}
    t = Tender(source="gem", source_id=f"GEM/2026/B/{n:07d}", title=fields.get("title", f"Item {n}"), status="extracted")
    s.add(t)
    s.flush()
    from tenders.extraction import typed_columns

    s.add(Extraction(tender_id=t.id, model="m", input_kind="text", fields=data,
                     **typed_columns(TenderFields.model_validate(data))))
    s.commit()


def test_search_filters(sessions):
    soon = (datetime.now(IST) + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M")
    past = (datetime.now(IST) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    with sessions() as s:
        _add(s, 1, title="Solar street lights", bid_end_datetime=soon, estimated_value_inr=2_000_000,
             eligibility={"min_avg_annual_turnover_inr": 5_000_000, "min_experience_years": 3, "mse_exemption": True})
        _add(s, 2, title="Solar pumps", bid_end_datetime=soon, estimated_value_inr=9_000_000,
             eligibility={"min_avg_annual_turnover_inr": 1_000_000, "min_experience_years": 1, "mse_exemption": False})
        _add(s, 3, title="Solar panels (closed)", bid_end_datetime=past, estimated_value_inr=1_000_000)
        _add(s, 4, title="Office chairs", bid_end_datetime=soon, estimated_value_inr=500_000)
        now = datetime.now(timezone.utc)

        def ids(**kw):
            return [t.source_id[-1] for t, _ in search(s, Filters(closing_after=now, **kw))]

        assert ids(keyword="solar") == ["1", "2"]
        assert sorted(ids(keyword="SOLAR", max_value=5_000_000)) == ["1"]
        assert ids(keyword="solar", my_turnover=2_000_000) == ["2"]  # 1 needs ₹50 L
        assert ids(keyword="solar", my_turnover=2_000_000, mse=True) == ["1", "2"]  # MSE exempt from turnover
        assert ids(keyword="solar", my_experience=2) == ["2"]
        assert [t.source_id[-1] for t, _ in search(s, Filters(keyword="solar"))] == ["3", "1", "2"]


def test_fmt_inr():
    assert fmt_inr(48_00_000) == "₹48.00 L"
    assert fmt_inr(1.5e7) == "₹1.50 Cr"
    assert fmt_inr(96_000) == "₹96,000"
    assert fmt_inr(None) == "-"
