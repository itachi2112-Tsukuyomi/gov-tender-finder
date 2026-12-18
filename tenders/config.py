from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/tenders"
    redis_url: str = "redis://localhost:6379/0"

    # Claude
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    # "default" turns on server-side refusal fallbacks; "off" sends plain requests.
    llm_fallbacks: Literal["default", "off"] = "default"
    # Text sent to Claude per document. GeM bid documents put the key terms on the
    # first pages, so long documents are cut after this many characters.
    max_document_chars: int = 150_000
    # Below this many characters of text per page a PDF is treated as scanned and
    # sent to Claude as a PDF (page images) instead of extracted text.
    min_chars_per_page: int = 200
    max_pdf_pages: int = 100

    # Where extraction runs: in the Celery worker, or in an AWS Lambda function.
    extractor: Literal["local", "lambda"] = "local"
    lambda_function_name: str = "tender-extractor"
    aws_region: str = "ap-south-1"

    # Downloaded documents: a local folder, or an S3 bucket (needed for the Lambda extractor).
    documents_dir: Path = ROOT / "data" / "documents"
    documents_bucket: str = ""

    # Scraping
    headless: bool = True
    # Leave empty to use Playwright's own browser (`playwright install chromium`).
    browser_executable_path: str = ""
    gem_base_url: str = "https://bidplus.gem.gov.in"
    cppp_base_url: str = "https://eprocure.gov.in"
    gem_max_pages: int = 60  # 10 bids per page
    cppp_max_pages: int = 30  # 10 tenders per page
    request_delay_s: float = 1.0
    timezone: str = "Asia/Kolkata"


@lru_cache
def get_settings() -> Settings:
    return Settings()
