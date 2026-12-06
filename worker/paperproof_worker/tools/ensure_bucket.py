"""One-shot: wait for object storage and create the bucket if missing."""

from __future__ import annotations

import os
import sys
import time

import boto3
from botocore.exceptions import BotoCoreError, ClientError


def main() -> int:
    s3 = boto3.client(
        "s3",
        endpoint_url=os.environ["PP_S3_ENDPOINT_URL"],
        aws_access_key_id=os.environ["PP_S3_ACCESS_KEY"],
        aws_secret_access_key=os.environ["PP_S3_SECRET_KEY"],
        region_name="us-east-1",
    )
    bucket = os.environ.get("PP_S3_BUCKET", "paperproof")
    deadline = time.monotonic() + 120
    while True:
        try:
            names = {b["Name"] for b in s3.list_buckets().get("Buckets", [])}
            if bucket not in names:
                s3.create_bucket(Bucket=bucket)
                print(f"created bucket {bucket}")
            else:
                print(f"bucket {bucket} exists")
            return 0
        except (BotoCoreError, ClientError) as e:
            if time.monotonic() > deadline:
                print(f"object storage not ready: {e}", file=sys.stderr)
                return 1
            time.sleep(2)


if __name__ == "__main__":
    sys.exit(main())
