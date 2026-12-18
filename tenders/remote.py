"""Where extraction runs.

LocalDocumentExtractor   reads the document from storage and calls Claude in-process
LambdaDocumentExtractor  invokes the AWS Lambda function in tenders/lambda_handler.py,
                         which does the same thing with the document in S3
"""

from __future__ import annotations

import json
from typing import Protocol

from tenders.extraction import ExtractionError, ExtractionResult, Extractor, TenderFields
from tenders.storage import DocumentStore


class DocumentExtractor(Protocol):
    def extract_ref(self, ref: str, kind: str, source: str, title: str | None) -> ExtractionResult: ...


class LocalDocumentExtractor:
    def __init__(self, store: DocumentStore, extractor: Extractor) -> None:
        self.store = store
        self.extractor = extractor

    def extract_ref(self, ref: str, kind: str, source: str, title: str | None) -> ExtractionResult:
        return self.extractor.extract(self.store.get(ref), kind, source, title)


class LambdaDocumentExtractor:
    def __init__(self, function_name: str, region: str, client=None) -> None:
        import boto3

        self.function_name = function_name
        self.client = client or boto3.client("lambda", region_name=region)

    def extract_ref(self, ref: str, kind: str, source: str, title: str | None) -> ExtractionResult:
        if not ref.startswith("s3://"):
            raise ValueError("the Lambda extractor needs documents in S3: set DOCUMENTS_BUCKET")
        resp = self.client.invoke(
            FunctionName=self.function_name,
            InvocationType="RequestResponse",
            Payload=json.dumps({"ref": ref, "kind": kind, "source": source, "title": title}).encode(),
        )
        payload = json.loads(resp["Payload"].read())
        if resp.get("FunctionError"):
            raise RuntimeError(f"Lambda failed: {payload.get('errorMessage', payload)}")
        return result_from_dict(payload)


def result_to_dict(result: ExtractionResult) -> dict:
    return {
        "fields": result.fields.model_dump(),
        "model": result.model,
        "input_kind": result.input_kind,
        "input_chars": result.input_chars,
        "pages": result.pages,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
    }


def result_from_dict(payload: dict) -> ExtractionResult:
    if "error" in payload:
        raise ExtractionError(payload["error"])
    return ExtractionResult(
        fields=TenderFields.model_validate(payload["fields"]),
        model=payload["model"],
        input_kind=payload["input_kind"],
        input_chars=payload.get("input_chars"),
        pages=payload.get("pages"),
        input_tokens=payload.get("input_tokens"),
        output_tokens=payload.get("output_tokens"),
    )
