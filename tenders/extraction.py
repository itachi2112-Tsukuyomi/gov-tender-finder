"""Structured extraction of eligibility, deadline and value with Claude.

One request per document. The response is constrained to the `TenderFields`
JSON schema (structured outputs), so it always parses; a field the document
doesn't state comes back as null rather than a guess.

This module only needs anthropic, pydantic and the PDF libraries, so it runs
unchanged inside the AWS Lambda function (see tenders/lambda_handler.py).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import anthropic
from pydantic import BaseModel, Field

from tenders.config import Settings
from tenders.pdf_text import pdf_text

FALLBACK_BETA = "server-side-fallback-2026-07-01"
IST = ZoneInfo("Asia/Kolkata")


class Eligibility(BaseModel):
    min_avg_annual_turnover_inr: float | None = Field(
        description="Minimum average annual turnover required of the bidder, in rupees. Convert lakh (1e5) and crore (1e7)."
    )
    turnover_years: int | None = Field(description="Number of financial years the turnover is averaged over.")
    min_experience_years: int | None = Field(description="Years of past experience required for same or similar work.")
    past_performance_percent: float | None = Field(
        description="Required past supply/performance as a percent of the bid quantity (GeM 'Past Performance')."
    )
    similar_work_requirement: str | None = Field(description="One-sentence summary of the similar-work criterion, if any.")
    mse_exemption: bool | None = Field(description="Are MSEs exempt from the experience and turnover criteria?")
    startup_exemption: bool | None = Field(description="Are startups exempt from the experience and turnover criteria?")
    oem_authorisation_required: bool | None = Field(description="Must resellers submit an OEM authorisation certificate?")
    required_documents: list[str] = Field(description="Documents the bidder must upload, as short names.")
    other_conditions: list[str] = Field(description="Other eligibility conditions, one short phrase each.")


class TenderFields(BaseModel):
    bid_end_datetime: str | None = Field(
        description="Bid submission deadline in IST as YYYY-MM-DDTHH:MM. If a corrigendum extends it, the latest one."
    )
    bid_opening_datetime: str | None = Field(description="Technical bid opening time in IST as YYYY-MM-DDTHH:MM.")
    estimated_value_inr: float | None = Field(description="Estimated bid or tender value in rupees.")
    emd_required: bool | None = Field(description="Is an Earnest Money Deposit required?")
    emd_amount_inr: float | None = Field(description="EMD amount in rupees.")
    epbg_percent: float | None = Field(description="Performance bank guarantee as a percent of contract value.")
    contract_period: str | None = Field(description="Contract or delivery period as written, e.g. '1 Year' or '90 days'.")
    item_category: str | None = Field(description="What is being procured, in a few words.")
    eligibility: Eligibility


SYSTEM = """\
You extract key terms from Indian government tender documents (GeM bid documents and CPPP tender \
notices) into a fixed JSON schema.

Rules:
- Use only what the document states. If a field is not stated, return null (or an empty list). Do not infer \
values from typical tenders.
- Amounts are in rupees as plain numbers: "25 Lakh" -> 2500000, "1.5 Crore" -> 15000000, "₹ 4,50,000" -> 450000.
- Dates and times are IST, formatted YYYY-MM-DDTHH:MM (24-hour). Indian documents write dates day first: \
"05-01-2026" is 5 January 2026.
- GeM documents label fields like "Bid End Date/Time", "Bid Opening Date/Time", "Minimum Average Annual \
Turnover of the bidder", "Years of Past Experience Required", "MSE Exemption for Years Of Experience and \
Turnover", "Startup Exemption for Years Of Experience and Turnover", "EMD Detail", "ePBG Detail", \
"Estimated Bid Value". Many labels also appear in Hindi; read either.
- "Yes"/"No" next to an exemption or requirement maps to true/false.
- If the document says an EMD is not required, or the EMD amount is 0, set emd_required to false.
- If a corrigendum or date extension is included, use the latest deadline.
"""


class ExtractionError(Exception):
    pass


@dataclass
class ExtractionResult:
    fields: TenderFields
    model: str
    input_kind: str  # text | pdf
    input_chars: int | None
    pages: int | None
    input_tokens: int | None
    output_tokens: int | None


class Extractor:
    def __init__(self, client: anthropic.Anthropic, settings: Settings) -> None:
        self.client = client
        self.settings = settings

    def extract(self, data: bytes, kind: str, source: str, title: str | None = None) -> ExtractionResult:
        """`kind` is "pdf" for a tender document or "text" for a notice page's text."""
        header = f"Source: {source.upper()}\n" + (f"Title: {title}\n" if title else "")
        pages = None
        if kind == "pdf":
            doc = pdf_text(data, self.settings.max_document_chars)
            pages = doc.pages
            if doc.pages == 0:
                raise ExtractionError("PDF has no pages")
            if doc.chars_per_page >= self.settings.min_chars_per_page:
                note = "\n[Document truncated here.]" if doc.truncated else ""
                text = doc.text + note
                content: list[dict[str, Any]] = [{"type": "text", "text": f"{header}\n<document>\n{text}\n</document>"}]
                input_kind, input_chars = "text", len(text)
            elif doc.pages <= self.settings.max_pdf_pages:
                # Scanned PDF: let Claude read the page images.
                content = [
                    {"type": "document", "source": {
                        "type": "base64", "media_type": "application/pdf", "data": base64.standard_b64encode(data).decode(),
                    }},
                    {"type": "text", "text": header},
                ]
                input_kind, input_chars = "pdf", None
            else:
                raise ExtractionError(f"scanned PDF with {doc.pages} pages (limit {self.settings.max_pdf_pages})")
        elif kind == "text":
            text = data.decode("utf-8", errors="replace")[: self.settings.max_document_chars]
            content = [{"type": "text", "text": f"{header}\n<document>\n{text}\n</document>"}]
            input_kind, input_chars = "text", len(text)
        else:
            raise ValueError(f"unknown document kind {kind!r}")

        response = self.client.beta.messages.parse(**self._request(content))
        if response.stop_reason == "refusal":
            raise ExtractionError("request declined")
        if response.stop_reason == "max_tokens":
            raise ExtractionError("output cut off at max_tokens")
        if response.parsed_output is None:
            raise ExtractionError("no structured output in response")
        return ExtractionResult(
            fields=response.parsed_output,
            model=response.model,
            input_kind=input_kind,
            input_chars=input_chars,
            pages=pages,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )

    def _request(self, content: list[dict[str, Any]]) -> dict[str, Any]:
        req: dict[str, Any] = {
            "model": self.settings.llm_model,
            "max_tokens": 16000,
            "system": SYSTEM,
            "messages": [{"role": "user", "content": content}],
            "output_format": TenderFields,
            "output_config": {"effort": self.settings.llm_effort},
        }
        if self.settings.llm_fallbacks == "default":
            req["betas"] = [FALLBACK_BETA]
            req["fallbacks"] = "default"
        return req


def parse_ist(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def typed_columns(fields: TenderFields) -> dict[str, Any]:
    """The filterable columns stored next to the full JSON."""
    e = fields.eligibility
    return {
        "bid_end_at": parse_ist(fields.bid_end_datetime),
        "estimated_value_inr": fields.estimated_value_inr,
        "emd_amount_inr": fields.emd_amount_inr,
        "min_turnover_inr": e.min_avg_annual_turnover_inr,
        "min_experience_years": e.min_experience_years,
        "mse_exemption": e.mse_exemption,
        "startup_exemption": e.startup_exemption,
    }
