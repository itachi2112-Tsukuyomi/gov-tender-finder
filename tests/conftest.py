from __future__ import annotations

import os
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse, parse_qs

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from tenders.config import Settings
from tenders.db import Base, make_sessionmaker

FIXTURES = Path(__file__).parent / "fixtures"
TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/tenders_test")
SAMPLE_PDF = FIXTURES / "sample_gem_bid.pdf"


@pytest.fixture
def settings(tmp_path) -> Settings:
    # _env_file=None and explicit values so a developer's .env or shell can't change test behaviour.
    return Settings(
        _env_file=None,
        database_url=TEST_DB,
        llm_model="claude-opus-5-5",
        llm_effort="medium",
        llm_fallbacks="default",
        documents_dir=tmp_path / "docs",
        documents_bucket="",
        extractor="local",
        request_delay_s=0,
        browser_executable_path=os.environ.get("BROWSER_EXECUTABLE_PATH", ""),
    )


@pytest.fixture(scope="session")
def db_url() -> str:
    url = make_url(TEST_DB)
    try:
        admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            if not c.scalar(text("SELECT 1 FROM pg_database WHERE datname = :d"), {"d": url.database}):
                c.execute(text(f'CREATE DATABASE "{url.database}"'))
        admin.dispose()
    except OperationalError as e:
        pytest.skip(f"PostgreSQL not reachable at {url.render_as_string(hide_password=True)}: {e.orig}")
    return TEST_DB


@pytest.fixture
def sessions(db_url):
    engine = create_engine(db_url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    engine.dispose()
    return make_sessionmaker(db_url)


# ---------------------------------------------------------------- fake Claude
class FakeMessages:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.requests: list[dict] = []

    def parse(self, **kwargs):
        self.requests.append(kwargs)
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        if isinstance(out, SimpleNamespace):
            return out
        return SimpleNamespace(
            stop_reason="end_turn",
            parsed_output=kwargs["output_format"].model_validate(out),
            model=kwargs["model"],
            usage=SimpleNamespace(input_tokens=1234, output_tokens=210),
        )


class FakeClaude:
    def __init__(self, *outputs):
        self.beta = SimpleNamespace(messages=FakeMessages(outputs))

    @property
    def requests(self):
        return self.beta.messages.requests


SAMPLE_FIELDS = {
    "bid_end_datetime": "2027-01-05T15:00",
    "bid_opening_datetime": "2027-01-05T15:30",
    "estimated_value_inr": 4800000,
    "emd_required": True,
    "emd_amount_inr": 96000,
    "epbg_percent": 5.0,
    "contract_period": "30 days",
    "item_category": "Desktop Computers",
    "eligibility": {
        "min_avg_annual_turnover_inr": 3000000,
        "turnover_years": 3,
        "min_experience_years": 3,
        "past_performance_percent": 30,
        "similar_work_requirement": None,
        "mse_exemption": True,
        "startup_exemption": False,
        "oem_authorisation_required": True,
        "required_documents": ["Experience Criteria", "Past Performance", "Bidder Turnover", "OEM Authorization Certificate"],
        "other_conditions": ["Authorised service centre in Maharashtra"],
    },
}


# --------------------------------------------------- local stand-in portals
class PortalHandler(SimpleHTTPRequestHandler):
    """Serves the fixture pages at the same paths the real portals use."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        page = parse_qs(u.query).get("page", ["0"])[0]
        if u.path == "/all-bids":
            return self._file("gem_all_bids_2.html" if page == "2" else "gem_all_bids_1.html", "text/html")
        if u.path.startswith("/showbidDocument/"):
            if u.path.endswith("9000002"):
                # GeM sometimes answers with an HTML page (captcha, error) instead of the PDF.
                return self._send(b"<html><body>Please verify you are human</body></html>", "text/html")
            return self._file("sample_gem_bid.pdf", "application/pdf")
        if u.path == "/cppp/latestactivetendersnew/cpppdata":
            return self._file(f"cppp_list_{min(int(page), 2)}.html", "text/html")
        if u.path.startswith("/cppp/tendersfullview/"):
            return self._file("cppp_detail.html", "text/html")
        self.send_error(404)

    def _file(self, name, ctype):
        self._send((FIXTURES / name).read_bytes(), ctype)

    def _send(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="session")
def portal_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(PortalHandler, directory=str(FIXTURES)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
def portal_settings(settings, portal_url) -> Settings:
    return settings.model_copy(update={"gem_base_url": portal_url, "cppp_base_url": portal_url})
