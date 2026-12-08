-- PDF 임베딩 파이프라인 작업 DB (postgres-consumer / consumer DB / pdf 스키마)
--
-- public 스키마가 아닌 pdf 스키마를 쓰는 이유:
--   CDC DAG(cdc_iceberg_to_consumer)가 원본 DB 의 테이블을 consumer.public 으로 복제한다.
--   원본에 documents 테이블이 있어서 public.documents 를 쓰면 이름이 충돌한다.
--
-- 반복 실행해도 안전하다 (IF NOT EXISTS). pdf-embedding-init 컨테이너가 기동 시 적용한다.

CREATE SCHEMA IF NOT EXISTS pdf;

-- ---------------------------------------------------------------------------
-- documents: SeaweedFS 에 있는 PDF 1개 = 1행 (경로 기준)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pdf.documents (
    id                uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    bucket            text        NOT NULL,
    file_path         text        NOT NULL,              -- 버킷 안의 object key
    file_name         text        NOT NULL,              -- 표시용 파일명 (NFC 정규화)
    file_hash         char(64)    NOT NULL,              -- SHA-256
    file_size         bigint      NOT NULL,
    etag              text,                              -- S3 ETag: 변경 감지용 (해시 재계산 회피)
    -- PENDING → PROCESSING → SUCCESS / FAILED
    -- DUPLICATE: 같은 내용의 PDF 가 이미 있음 (duplicate_of) → 임베딩하지 않는다
    -- DELETED  : 저장소에서 사라짐 → 벡터/Iceberg 데이터 삭제 대상
    status            text        NOT NULL DEFAULT 'PENDING'
                      CHECK (status IN ('PENDING', 'PROCESSING', 'SUCCESS', 'FAILED', 'DUPLICATE', 'DELETED')),
    duplicate_of      uuid        REFERENCES pdf.documents (id),
    page_count        int,
    chunk_count       int,
    ocr_mode          text,                              -- text_layer / full_page_ocr
    parser_version    text,
    chunking_version  text,
    embedding_model   text,
    embedding_version text,
    last_error        text,
    indexed_at        timestamptz,
    deleted_at        timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (bucket, file_path)
);

-- 같은 내용(해시)의 "살아 있는" 문서는 1개만 → 중복 등록·중복 임베딩 방지의 최종 방어선
CREATE UNIQUE INDEX IF NOT EXISTS documents_active_hash_uq
    ON pdf.documents (file_hash) WHERE status NOT IN ('DUPLICATE', 'DELETED');
CREATE INDEX IF NOT EXISTS documents_status_idx ON pdf.documents (status);
CREATE INDEX IF NOT EXISTS documents_duplicate_of_idx ON pdf.documents (duplicate_of) WHERE duplicate_of IS NOT NULL;

-- ---------------------------------------------------------------------------
-- document_jobs: 작업 큐. Worker 가 FOR UPDATE SKIP LOCKED 로 1건씩 선점한다.
-- 지난 작업 행은 지우지 않는다 → 문서별 처리 이력
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pdf.document_jobs (
    id               uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id      uuid        NOT NULL REFERENCES pdf.documents (id) ON DELETE CASCADE,
    -- INDEX  : 파싱부터 전체 처리
    -- REEMBED: Iceberg 에 저장된 청크로 임베딩만 다시 (모델 변경 시)
    -- DELETE : Qdrant/Iceberg/캐시에서 문서 데이터 삭제
    operation        text        NOT NULL CHECK (operation IN ('INDEX', 'REEMBED', 'DELETE')),
    status           text        NOT NULL DEFAULT 'PENDING'
                     CHECK (status IN ('PENDING', 'PROCESSING', 'SUCCESS', 'FAILED')),
    -- 현재(실패 시: 실패한) 처리 단계
    -- PARSING → CHUNKING → EMBEDDING → VECTOR_UPSERT → ICEBERG_WRITE → SUCCESS  (DELETE 는 CLEANUP)
    stage            text,
    batch_id         text,                               -- 이 작업을 만든 Airflow 실행/배치
    retry_count      int         NOT NULL DEFAULT 0,     -- 지금까지 실패한 횟수
    max_retries      int         NOT NULL DEFAULT 3,
    error_message    text,
    worker_id        text,
    lease_token      uuid,                               -- 선점할 때마다 새로 발급 (늦게 끝난 이전 Worker 의 쓰기 차단)
    locked_at        timestamptz,
    lease_expires_at timestamptz,
    available_at     timestamptz NOT NULL DEFAULT now(), -- 재시도 대기(backoff) 후 다시 가져갈 수 있는 시각
    file_hash        char(64),                           -- 이 작업이 처리한 파일 해시 (단계 이어하기 판단용)
    started_at       timestamptz,
    finished_at      timestamptz,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);

-- 문서당 진행 중인 작업은 1개만 → 같은 문서를 두 Worker 가 동시에 처리하지 않는다
CREATE UNIQUE INDEX IF NOT EXISTS document_jobs_active_uq
    ON pdf.document_jobs (document_id) WHERE status IN ('PENDING', 'PROCESSING');
CREATE INDEX IF NOT EXISTS document_jobs_claim_idx
    ON pdf.document_jobs (available_at, created_at) WHERE status = 'PENDING';
CREATE INDEX IF NOT EXISTS document_jobs_lease_idx
    ON pdf.document_jobs (lease_expires_at) WHERE status = 'PROCESSING';
CREATE INDEX IF NOT EXISTS document_jobs_document_idx ON pdf.document_jobs (document_id, created_at);

-- ---------------------------------------------------------------------------
-- document_job_logs: 단계별 처리 로그 (시작/완료/실패, 소요 시간)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pdf.document_job_logs (
    id          bigserial   PRIMARY KEY,
    job_id      uuid        NOT NULL REFERENCES pdf.document_jobs (id) ON DELETE CASCADE,
    document_id uuid        NOT NULL,
    worker_id   text,
    stage       text,
    level       text        NOT NULL,                    -- INFO / WARN / ERROR
    message     text        NOT NULL,
    elapsed_ms  int,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS document_job_logs_job_idx ON pdf.document_job_logs (job_id, id);

-- ---------------------------------------------------------------------------
-- workers: Worker 생존 신호 (Airflow 모니터링용)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pdf.workers (
    worker_id      text        PRIMARY KEY,
    started_at     timestamptz NOT NULL DEFAULT now(),
    last_seen_at   timestamptz NOT NULL DEFAULT now(),
    current_job_id uuid,
    embedding      text                                  -- 이 Worker 의 임베딩 설정 (model@version)
);
