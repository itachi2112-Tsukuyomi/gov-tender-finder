"""Text from tender PDFs.

GeM bid documents are digital PDFs, so plain text extraction works and is far
cheaper to send to Claude than page images. Scanned PDFs (little or no text
layer) are detected here and sent to Claude as a PDF instead.
"""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass
class DocumentText:
    text: str
    pages: int  # pages in the PDF
    pages_read: int  # pages whose text is in `text`
    truncated: bool

    @property
    def chars_per_page(self) -> float:
        body = re.sub(r"--- page \d+ ---", "", self.text)
        return len(body.strip()) / self.pages_read if self.pages_read else 0.0


def clean(text: str) -> str:
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def pdf_text(data: bytes, max_chars: int) -> DocumentText:
    try:
        return _with_pdfplumber(data, max_chars)
    except Exception as e:  # malformed PDFs: try the other parser before giving up
        log.warning("pdfplumber failed (%s), trying pypdf", e)
        return _with_pypdf(data, max_chars)


def _with_pdfplumber(data: bytes, max_chars: int) -> DocumentText:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return _collect((p.extract_text() or "" for p in pdf.pages), len(pdf.pages), max_chars)


def _with_pypdf(data: bytes, max_chars: int) -> DocumentText:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return _collect((p.extract_text() or "" for p in reader.pages), len(reader.pages), max_chars)


def _collect(page_texts, pages: int, max_chars: int) -> DocumentText:
    parts: list[str] = []
    size = 0
    read = 0
    for i, raw in enumerate(page_texts, 1):
        chunk = f"--- page {i} ---\n{clean(raw)}"
        room = max_chars - size
        if len(chunk) > room:
            parts.append(chunk[: max(0, room)])
            return DocumentText("\n\n".join(parts), pages, i, truncated=True)
        parts.append(chunk)
        size += len(chunk) + 2
        read = i
    return DocumentText("\n\n".join(parts), pages, read, truncated=False)
