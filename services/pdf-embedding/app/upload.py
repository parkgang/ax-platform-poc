"""로컬 PDF 를 SeaweedFS pdf 버킷에 올린다.

1) 기동 시 시드: pdf-embedding-init 이 PDF_SEED_DIR(services/qdrant/data/pdf 마운트)을 자동으로 올린다.
2) 수동 업로드 (테스트·추가 적재):

    docker compose run --rm --no-deps \\
      -v "$PWD/my-pdfs:/data:ro" \\
      pdf-embedding-worker python -m app.upload /data --prefix uploads/

- 이미 같은 내용(같은 크기·MD5)이 있으면 건너뛴다 → 기동할 때마다 실행해도 다시 올리지 않는다.
- object key 는 NFC 로 정규화한다. macOS 파일명은 한글이 자모 분리형(NFD)이라
  그대로 올리면 같은 이름이 다른 key 로 보인다.
- 업로드만 한다. 등록·처리는 Airflow DAG(pdf_embedding_pipeline)가 다음 주기에 알아서 한다.
"""

import argparse
import hashlib
import unicodedata
from collections import Counter
from pathlib import Path

from botocore.exceptions import ClientError

from app import config
from app.services import storage_service


def _same_object_exists(key: str, path: Path) -> bool:
    try:
        head = storage_service.client().head_object(Bucket=config.PDF_BUCKET, Key=key)
    except ClientError as error:
        if error.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise
    if head["ContentLength"] != path.stat().st_size:
        return False
    etag = head["ETag"].strip('"')
    if "-" in etag:  # 멀티파트 업로드 ETag 는 MD5 가 아니다 → 크기가 같으면 같은 파일로 본다
        return True
    return etag == hashlib.md5(path.read_bytes()).hexdigest()


def upload_path(path: str | Path, prefix: str = "", skip_unchanged: bool = True) -> Counter:
    """파일 1개 또는 폴더 아래 *.pdf 를 올린다. 반환: {'uploaded': n, 'skipped': n}"""
    root = Path(path)
    files = [root] if root.is_file() else sorted(root.rglob("*.pdf"))
    storage_service.ensure_bucket(config.PDF_BUCKET)

    stats: Counter = Counter()
    for file in files:
        relative = file.name if root.is_file() else file.relative_to(root).as_posix()
        key = unicodedata.normalize("NFC", f"{prefix}{relative}")
        if skip_unchanged and _same_object_exists(key, file):
            stats["skipped"] += 1
            continue
        storage_service.client().upload_file(
            str(file), config.PDF_BUCKET, key, ExtraArgs={"ContentType": "application/pdf"}
        )
        stats["uploaded"] += 1
        print(f"업로드 s3://{config.PDF_BUCKET}/{key}")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", help="PDF 파일 또는 폴더")
    parser.add_argument("--prefix", default="", help="버킷 안의 경로 접두사 (예: uploads/)")
    parser.add_argument("--force", action="store_true", help="같은 파일이 있어도 다시 올린다")
    args = parser.parse_args()

    stats = upload_path(args.path, args.prefix, skip_unchanged=not args.force)
    print(f"업로드 {stats['uploaded']}개, 이미 있어서 건너뜀 {stats['skipped']}개")


if __name__ == "__main__":
    main()
