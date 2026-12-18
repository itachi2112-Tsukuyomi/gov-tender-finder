"""Document storage: a local folder or an S3 bucket.

Documents are addressed by content hash, so re-downloading the same PDF is a no-op.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Protocol

from tenders.config import Settings


class DocumentStore(Protocol):
    def put(self, source: str, data: bytes, suffix: str) -> tuple[str, str]:
        """Store bytes, return (ref, sha256)."""

    def get(self, ref: str) -> bytes: ...


class LocalStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def put(self, source: str, data: bytes, suffix: str) -> tuple[str, str]:
        sha = hashlib.sha256(data).hexdigest()
        path = self.root / source / f"{sha}{suffix}"
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(data)
        return str(path), sha

    def get(self, ref: str) -> bytes:
        return Path(ref).read_bytes()


class S3Store:
    def __init__(self, bucket: str, region: str, client=None) -> None:
        import boto3

        self.bucket = bucket
        self.s3 = client or boto3.client("s3", region_name=region)

    def put(self, source: str, data: bytes, suffix: str) -> tuple[str, str]:
        sha = hashlib.sha256(data).hexdigest()
        key = f"documents/{source}/{sha}{suffix}"
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data)
        return f"s3://{self.bucket}/{key}", sha

    def get(self, ref: str) -> bytes:
        bucket, key = split_s3(ref)
        return self.s3.get_object(Bucket=bucket, Key=key)["Body"].read()


def split_s3(ref: str) -> tuple[str, str]:
    if not ref.startswith("s3://"):
        raise ValueError(f"not an s3:// ref: {ref}")
    bucket, _, key = ref[5:].partition("/")
    return bucket, key


def make_store(settings: Settings) -> DocumentStore:
    if settings.documents_bucket:
        return S3Store(settings.documents_bucket, settings.aws_region)
    return LocalStore(settings.documents_dir)
