"""Object storage (S3 API) access for the worker."""

from __future__ import annotations

import hashlib
from typing import Any

import boto3
from botocore.config import Config as BotoConfig


class BlobStore:
    def __init__(self, endpoint: str, access_key: str, secret_key: str, bucket: str):
        self.bucket = bucket
        self._s3: Any = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=BotoConfig(signature_version="s3v4", retries={"max_attempts": 3, "mode": "standard"}),
            region_name="us-east-1",
        )

    def get(self, key: str, max_bytes: int) -> bytes:
        obj = self._s3.get_object(Bucket=self.bucket, Key=key)
        if int(obj["ContentLength"]) > max_bytes:
            raise ValueError(f"object {key} exceeds {max_bytes} bytes")
        data: bytes = obj["Body"].read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError(f"object {key} exceeds {max_bytes} bytes")
        return data

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self._s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def list(self, prefix: str) -> list[str]:
        pages = self._s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix)
        return [o["Key"] for page in pages for o in page.get("Contents", [])]

    def delete(self, key: str) -> None:
        """Deleting what is not there is not an error."""
        self._s3.delete_object(Bucket=self.bucket, Key=key)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
