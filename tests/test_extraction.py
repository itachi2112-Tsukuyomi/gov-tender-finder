import base64
from datetime import datetime
from types import SimpleNamespace

import pytest
from fpdf import FPDF

from tenders.extraction import IST, ExtractionError, Extractor, TenderFields, parse_ist, typed_columns
from tenders.pdf_text import pdf_text

from .conftest import SAMPLE_FIELDS, SAMPLE_PDF, FakeClaude


def scanned_pdf(pages: int) -> bytes:
    pdf = FPDF()
    for _ in range(pages):
        pdf.add_page()
        pdf.rect(20, 20, 100, 60)  # a drawing, no text layer
    return bytes(pdf.output())


def test_pdf_text_reads_sample():
    doc = pdf_text(SAMPLE_PDF.read_bytes(), 150_000)
    assert doc.pages == 2 and doc.pages_read == 2 and not doc.truncated
    assert "Bid End Date/Time: 05-01-2027 15:00:00" in doc.text
    assert "--- page 2 ---" in doc.text


def test_pdf_text_truncates():
    doc = pdf_text(SAMPLE_PDF.read_bytes(), 300)
    assert doc.truncated and len(doc.text) == 300 and doc.pages_read == 1


def test_text_request_shape(settings):
    claude = FakeClaude(SAMPLE_FIELDS)
    result = Extractor(claude, settings).extract(SAMPLE_PDF.read_bytes(), "pdf", "gem", "Desktop Computers")
    req = claude.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["output_format"] is TenderFields
    assert req["output_config"] == {"effort": "medium"}
    assert req["betas"] == ["server-side-fallback-2026-07-01"] and req["fallbacks"] == "default"
    assert "thinking" not in req and "tool_choice" not in req
    (block,) = req["messages"][0]["content"]
    assert block["type"] == "text"
    assert "Source: GEM\nTitle: Desktop Computers" in block["text"]
    assert "Estimated Bid Value: 48,00,000" in block["text"]
    assert result.input_kind == "text" and result.pages == 2
    assert result.fields.eligibility.min_avg_annual_turnover_inr == 3_000_000
    assert (result.input_tokens, result.output_tokens) == (1234, 210)


def test_fallbacks_off(settings):
    claude = FakeClaude(SAMPLE_FIELDS)
    Extractor(claude, settings.model_copy(update={"llm_fallbacks": "off"})).extract(b"notice text", "text", "cppp")
    assert "betas" not in claude.requests[0] and "fallbacks" not in claude.requests[0]


def test_scanned_pdf_sent_as_document(settings):
    data = scanned_pdf(2)
    claude = FakeClaude(SAMPLE_FIELDS)
    result = Extractor(claude, settings).extract(data, "pdf", "gem")
    doc_block, text_block = claude.requests[0]["messages"][0]["content"]
    assert doc_block["type"] == "document"
    assert doc_block["source"]["media_type"] == "application/pdf"
    assert base64.standard_b64decode(doc_block["source"]["data"]) == data
    assert text_block == {"type": "text", "text": "Source: GEM\n"}
    assert result.input_kind == "pdf"


def test_long_scanned_pdf_rejected(settings):
    claude = FakeClaude()
    with pytest.raises(ExtractionError, match="scanned PDF with 3 pages"):
        Extractor(claude, settings.model_copy(update={"max_pdf_pages": 2})).extract(scanned_pdf(3), "pdf", "gem")
    assert claude.requests == []


@pytest.mark.parametrize("stop_reason,msg", [("refusal", "declined"), ("max_tokens", "cut off")])
def test_bad_stop_reasons(settings, stop_reason, msg):
    resp = SimpleNamespace(stop_reason=stop_reason, parsed_output=None, model="m", usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    with pytest.raises(ExtractionError, match=msg):
        Extractor(FakeClaude(resp), settings).extract(b"text", "text", "cppp")


def test_typed_columns():
    cols = typed_columns(TenderFields.model_validate(SAMPLE_FIELDS))
    assert cols["bid_end_at"] == datetime(2027, 1, 5, 15, 0, tzinfo=IST)
    assert cols["estimated_value_inr"] == 4_800_000
    assert cols["min_turnover_inr"] == 3_000_000
    assert cols["mse_exemption"] is True and cols["startup_exemption"] is False


def test_parse_ist_tolerates_bad_values():
    assert parse_ist("2027-01-05") == datetime(2027, 1, 5, tzinfo=IST)
    assert parse_ist("5 Jan") is None
    assert parse_ist(None) is None


def test_output_schema_is_strict_compatible():
    from anthropic.lib._parse._transform import transform_schema

    schema = transform_schema(TenderFields)
    elig = schema["$defs"]["Eligibility"]
    assert schema["additionalProperties"] is False and elig["additionalProperties"] is False
    assert set(schema["required"]) == set(TenderFields.model_fields)
    assert set(elig["required"]) == set(elig["properties"])
