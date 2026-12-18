import io
import json

import pytest

from tenders import lambda_handler
from tenders.extraction import ExtractionError
from tenders.remote import LambdaDocumentExtractor, result_from_dict
from tenders.storage import S3Store, split_s3

from .conftest import SAMPLE_FIELDS, SAMPLE_PDF, FakeClaude


class FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body):
        self.objects[(Bucket, Key)] = Body

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}


def test_s3_store_roundtrip():
    s3 = FakeS3()
    store = S3Store("bucket", "ap-south-1", client=s3)
    ref, sha = store.put("gem", b"%PDF-1.4 x", ".pdf")
    assert ref == f"s3://bucket/documents/gem/{sha}.pdf"
    assert store.get(ref) == b"%PDF-1.4 x"
    assert split_s3(ref) == ("bucket", f"documents/gem/{sha}.pdf")


def test_lambda_handler_extracts_from_s3(monkeypatch, settings):
    monkeypatch.setattr(lambda_handler, "_settings", lambda: settings)
    s3 = FakeS3()
    ref, _ = S3Store("docs", "ap-south-1", client=s3).put("gem", SAMPLE_PDF.read_bytes(), ".pdf")
    claude = FakeClaude(SAMPLE_FIELDS)
    out = lambda_handler.handler({"ref": ref, "kind": "pdf", "source": "gem", "title": "Desktops"}, None, client=claude, s3=s3)
    json.dumps(out)  # must be JSON-serialisable for Lambda
    assert out["fields"]["estimated_value_inr"] == 4_800_000
    assert out["input_kind"] == "text" and out["pages"] == 2
    assert "Estimated Bid Value: 48,00,000" in claude.requests[0]["messages"][0]["content"][0]["text"]


def test_lambda_handler_reports_extraction_errors(monkeypatch, settings):
    monkeypatch.setattr(lambda_handler, "_settings", lambda: settings)
    s3 = FakeS3()
    ref, _ = S3Store("docs", "ap-south-1", client=s3).put("cppp", b"notice", ".txt")
    from types import SimpleNamespace

    refused = SimpleNamespace(stop_reason="refusal", parsed_output=None, model="m", usage=None)
    out = lambda_handler.handler({"ref": ref, "kind": "text", "source": "cppp"}, None, client=FakeClaude(refused), s3=s3)
    assert out == {"error": "request declined"}


class FakeLambda:
    def __init__(self, payload, function_error=None):
        self.payload, self.function_error, self.calls = payload, function_error, []

    def invoke(self, **kw):
        self.calls.append(kw)
        resp = {"Payload": io.BytesIO(json.dumps(self.payload).encode())}
        if self.function_error:
            resp["FunctionError"] = self.function_error
        return resp


def test_lambda_extractor_invokes_function():
    payload = {"fields": SAMPLE_FIELDS, "model": "claude-opus-5-5", "input_kind": "text", "input_chars": 900,
               "pages": 2, "input_tokens": 1000, "output_tokens": 200}
    fake = FakeLambda(payload)
    result = LambdaDocumentExtractor("tender-extractor", "ap-south-1", client=fake).extract_ref("s3://b/k.pdf", "pdf", "gem", "t")
    assert json.loads(fake.calls[0]["Payload"]) == {"ref": "s3://b/k.pdf", "kind": "pdf", "source": "gem", "title": "t"}
    assert fake.calls[0]["FunctionName"] == "tender-extractor"
    assert result.fields.emd_amount_inr == 96_000


def test_lambda_extractor_errors():
    with pytest.raises(ValueError, match="DOCUMENTS_BUCKET"):
        LambdaDocumentExtractor("f", "r", client=FakeLambda({})).extract_ref("/local/file.pdf", "pdf", "gem", None)
    with pytest.raises(ExtractionError, match="declined"):
        LambdaDocumentExtractor("f", "r", client=FakeLambda({"error": "request declined"})).extract_ref("s3://b/k", "pdf", "gem", None)
    with pytest.raises(RuntimeError, match="Lambda failed"):
        LambdaDocumentExtractor("f", "r", client=FakeLambda({"errorMessage": "boom"}, "Unhandled")).extract_ref("s3://b/k", "pdf", "gem", None)
    with pytest.raises(ExtractionError):
        result_from_dict({"error": "x"})
