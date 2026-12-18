"""AWS Lambda entry point for extraction.

Event:   {"ref": "s3://bucket/documents/gem/<sha>.pdf", "kind": "pdf", "source": "gem", "title": "..."}
Returns: the extracted fields and token usage, or {"error": "..."} when the
         document can't be extracted (scanned and too long, declined, ...).

Configure the function with ANTHROPIC_API_KEY (from Secrets Manager or an
encrypted environment variable) and the LLM_* settings; it needs s3:GetObject
on the documents bucket. See lambda/Dockerfile.
"""

from __future__ import annotations

from functools import lru_cache

import anthropic

from tenders.config import Settings
from tenders.extraction import ExtractionError, Extractor
from tenders.remote import LocalDocumentExtractor, result_to_dict
from tenders.storage import S3Store, split_s3


@lru_cache
def _settings() -> Settings:
    return Settings()


@lru_cache
def _client() -> anthropic.Anthropic:
    return anthropic.Anthropic()


def handler(event: dict, context=None, *, client=None, s3=None) -> dict:
    settings = _settings()
    bucket, _ = split_s3(event["ref"])
    store = S3Store(bucket, settings.aws_region, client=s3)
    worker = LocalDocumentExtractor(store, Extractor(client or _client(), settings))
    try:
        result = worker.extract_ref(event["ref"], event.get("kind", "pdf"), event.get("source", "gem"), event.get("title"))
    except ExtractionError as e:
        return {"error": str(e)}
    return result_to_dict(result)
