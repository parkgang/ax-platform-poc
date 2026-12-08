"""SeaweedFS(S3 API) 접근: 원본 PDF 다운로드, 파싱 결과 캐시 저장/조회/삭제."""

from __future__ import annotations

import gzip
import json
from functools import lru_cache
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app import config


@lru_cache(maxsize=1)
def client():
    return boto3.client(
        "s3",
        endpoint_url=config.S3_ENDPOINT,
        aws_access_key_id=config.S3_ACCESS_KEY,
        aws_secret_access_key=config.S3_SECRET_KEY,
        region_name=config.S3_REGION,
        # SeaweedFS 는 path-style 주소만 지원한다 (버킷명을 호스트에 붙이는 방식 X)
        config=Config(
            s3={"addressing_style": "path"},
            retries={"max_attempts": 5, "mode": "standard"},
        ),
    )


def ensure_bucket(bucket: str) -> None:
    try:
        client().head_bucket(Bucket=bucket)
    except ClientError:
        client().create_bucket(Bucket=bucket)


def download(bucket: str, key: str, dest: Path) -> None:
    client().download_file(bucket, key, str(dest))


# ---- 파싱 결과 캐시 (artifact) ----
# 파싱(OCR)은 가장 비싼 단계라 결과를 저장해 둔다.
#   - 뒤 단계(임베딩·Qdrant·Iceberg)에서 실패해 재시도할 때 다시 파싱하지 않는다.
#   - 청킹 설정만 바뀐 재처리(reindex)에서도 OCR 을 다시 하지 않는다.
# 키에 file_hash 와 parser_version 을 넣어 파일이나 파서가 바뀌면 자동으로 새로 만든다.


def artifact_key(document_id, file_hash: str, name: str) -> str:
    return f"{document_id}/{file_hash.strip()}/{config.PARSER_VERSION}/{name}"


def put_json(key: str, data: dict) -> None:
    body = gzip.compress(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    client().put_object(
        Bucket=config.ARTIFACT_BUCKET,
        Key=key,
        Body=body,
        ContentType="application/json",
        ContentEncoding="gzip",
    )


def get_json(key: str) -> dict | None:
    try:
        obj = client().get_object(Bucket=config.ARTIFACT_BUCKET, Key=key)
    except ClientError as error:
        if error.response["Error"]["Code"] in ("NoSuchKey", "404"):
            return None
        raise
    return json.loads(gzip.decompress(obj["Body"].read()))


def delete_artifacts(document_id) -> int:
    """문서의 캐시를 모두 지운다 (문서 삭제 시)."""
    paginator = client().get_paginator("list_objects_v2")
    deleted = 0
    for page in paginator.paginate(Bucket=config.ARTIFACT_BUCKET, Prefix=f"{document_id}/"):
        keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if keys:
            client().delete_objects(Bucket=config.ARTIFACT_BUCKET, Delete={"Objects": keys})
            deleted += len(keys)
    return deleted
