# PDF Embedding Worker

SeaweedFS 에 올라온 PDF 를 **Docling(한국어 OCR) → 청킹 → BGE-M3 임베딩 → Qdrant + Iceberg** 로 적재하는 Worker 입니다.

Airflow DAG(`pdf_embedding_pipeline`)가 PDF 를 찾아 PostgreSQL 작업 큐에 등록하면, Worker 컨테이너들이 큐에서 작업을 하나씩 가져가 처리합니다. 처리량은 Worker 수로 늘립니다.

## 1. 전체 구조

```text
 PDF 업로드
     │
     ▼
 SeaweedFS  s3://pdf/**.pdf
     │
     │  2분마다
     ▼
 Airflow  pdf_embedding_pipeline          ← 오케스트레이션만 (파싱·임베딩 안 함)
   scan_storage → register_batch[100개씩] → sync_deletions → requeue_jobs → report_status
     │
     ▼
 PostgreSQL  postgres-consumer / consumer DB / pdf 스키마
   documents · document_jobs (작업 큐) · document_job_logs · workers
     │
     │  FOR UPDATE SKIP LOCKED (1건씩 선점, lease + heartbeat)
     ▼
 pdf-embedding-worker × N                 ← docker compose up -d --scale pdf-embedding-worker=N
   PARSING ──> CHUNKING ──> EMBEDDING ──> VECTOR_UPSERT ──> ICEBERG_WRITE
   Docling      Hybrid       BGE-M3        Qdrant            Iceberg
   EasyOCR ko   Chunker      (Ollama)      documents         pdf.document_chunks
     │
     └─ 파싱 결과 캐시: s3://pdf-artifacts/{document_id}/{sha256}/{parser_version}/docling.json.gz
```

| 저장소 | 위치 | 용도 |
| --- | --- | --- |
| SeaweedFS | `s3://pdf/` | PDF 원본 |
| SeaweedFS | `s3://pdf-artifacts/` | 파싱 결과 캐시 (재시도·재처리 때 OCR 을 다시 하지 않음) |
| PostgreSQL | `consumer` DB, `pdf` 스키마 | 문서 메타데이터, 작업 큐, 처리 이력 |
| Qdrant | 컬렉션 `documents` | 벡터 검색 (dense, sparse 슬롯은 Hybrid Search 용으로 비워 둠) |
| Iceberg | `iceberg.pdf.document_chunks` | 청크 원문 장기 보관, 재임베딩 원천 (Trino 로 조회) |

### PostgreSQL 을 `postgres-consumer` 의 `pdf` 스키마로 둔 이유

- CDC DAG(`cdc_iceberg_to_consumer`)가 원본 DB 테이블을 `consumer.public` 으로 복제하는데, 원본에 `documents` 테이블이 있습니다. `public.documents` 를 쓰면 **이름이 충돌**합니다.
- `airflow-postgres` 는 Airflow 메타데이터 DB 라 업무 데이터를 섞지 않습니다.
- 문서 메타데이터를 RAG API 가 읽는 consumer DB 에 두면, 검색 결과(`document_id`)로 원본 파일·처리 상태를 바로 조회할 수 있습니다.
- 대량 운영 시에는 작업 큐만 전용 인스턴스로 분리하는 것을 권장합니다 (Worker 폴링·heartbeat 쓰기가 서비스 DB 부하가 됨). `PDF_DATABASE_URL` / `PDF_PIPELINE_DB_URI` 만 바꾸면 됩니다.

## 2. 실행

```bash
ollama pull bge-m3          # 호스트(Mac)의 Ollama 임베딩 모델
make up                     # 전체 기동 (pdf-embedding-init → pdf-embedding-worker 포함)
```

처음 빌드는 Docling/torch 설치와 모델 다운로드 때문에 몇 분 걸립니다 (`make build s=pdf-embedding-worker`).

### 시드 PDF (기동 시 자동 업로드)

`pdf-embedding-init` 이 기동할 때 `services/qdrant/data/pdf/*.pdf`(46개)를 `s3://pdf/seed/` 로 올립니다. 그러면 DAG 다음 주기(최대 2분)에 등록되고 Worker 가 처리합니다. 별도 명령은 필요 없습니다.

- 파일은 `services/qdrant/data/pdf/` 에 두고 읽기 전용으로 마운트합니다.
- 같은 크기·MD5 파일이 이미 있으면 건너뜁니다. 그래서 다시 기동해도 중복으로 올리지 않고, 폴더의 파일을 바꾸면 그 파일만 다시 올라가서 재처리됩니다.
- 버킷에서 시드 파일을 지워도 다음 기동 때 다시 올라옵니다. 시드를 끄려면 `docker-compose.yml` 에서 `PDF_SEED_DIR` 을 비웁니다.

### PDF 추가로 올리기

```bash
docker compose run --rm --no-deps \
  -v "$PWD/my-pdfs:/data:ro" \
  pdf-embedding-worker python -m app.upload /data --prefix uploads/
```

AWS CLI 를 쓰면 `aws --endpoint-url http://localhost:8333 s3 cp a.pdf s3://pdf/uploads/` 로도 됩니다. **파이프라인은 로컬 폴더가 아니라 버킷만 봅니다.** 올리기만 하면 DAG 가 다음 주기(2분)에 알아서 등록하고 Worker 가 처리합니다. 바로 보려면 Airflow UI 에서 `pdf_embedding_pipeline` 을 Trigger 하세요.

### Worker 늘리기

```bash
docker compose up -d --scale pdf-embedding-worker=3
```

Worker 1개는 PDF 를 한 번에 1개씩 처리합니다 (Docling + EasyOCR ≈ 메모리 1.5~3GB). Stateless 라 컨테이너를 늘리기만 하면 됩니다. 기본 Ollama backend 는 모든 Worker 가 호스트 Ollama 1대를 같이 쓰므로, 대량 처리 시에는 `EMBEDDING_BACKEND=sentence_transformers` + GPU 노드로 바꾸는 것을 권장합니다.

## 3. 결과 확인

```bash
# 문서 상태
docker exec postgres-consumer psql -U admin -d consumer -c \
  "select file_name, status, ocr_mode, page_count, chunk_count from pdf.documents order by file_name"

# 작업 큐 / 단계별 로그
docker exec postgres-consumer psql -U admin -d consumer -c \
  "select status, stage, retry_count, worker_id, error_message from pdf.document_jobs order by created_at desc limit 10"
docker exec postgres-consumer psql -U admin -d consumer -c \
  "select stage, level, message, elapsed_ms from pdf.document_job_logs order by id desc limit 20"

# Qdrant
curl -s localhost:6333/collections/documents | jq '.result.points_count'

# Iceberg (Trino)
docker exec -it iceberg-trino trino --execute \
  "select file_name, count(*) chunks from iceberg.pdf.document_chunks group by 1"
```

## 4. 처리 상태와 안정성

### 작업 상태

```text
PENDING ──(Worker 선점)──> PROCESSING ──> SUCCESS
   ▲                           │
   └──── 재시도 대기 (backoff) ─┤  실패, retry_count ≤ max_retries
                               └──> FAILED  (재시도 소진 또는 손상된 PDF 같은 영구 오류)
```

문서 상태는 여기에 `DUPLICATE`(같은 내용의 PDF 가 이미 있음), `DELETED`(저장소에서 사라짐)가 더해집니다.

### 요구사항별 구현

| 요구사항 | 구현 |
| --- | --- |
| 동일 PDF 중복 등록 방지 | `(bucket, file_path)` UNIQUE. 다른 경로에 같은 내용(SHA-256)이 있으면 `DUPLICATE` 로 등록. 살아 있는 문서의 `file_hash` 는 partial unique index 로 1개만 허용 |
| 동일 PDF 중복 임베딩 방지 | 문서당 `PENDING/PROCESSING` 작업 1개(partial unique index) + 결정적 Point ID |
| Worker 비정상 종료 복구 | 처리 중 heartbeat 가 lease 를 30초마다 연장. 죽으면 연장이 멈추고, 만료(5분)되면 다른 Worker 가 회수해 재시도 |
| Lease 만료 재할당 | Worker 가 폴링할 때마다 만료 작업을 회수 (Airflow 없이도 복구됨). 선점마다 `lease_token` 을 새로 발급해, 늦게 끝난 이전 Worker 의 결과는 반영하지 않음 |
| 임베딩/모델 오류 재시도 | 호출 단위 짧은 재시도(지수 backoff) + 작업 단위 재시도(60초 × 2ⁿ, 최대 1시간) |
| Qdrant/Iceberg 일시 장애 | 위와 같음. Iceberg 동시 커밋 충돌은 테이블을 다시 읽고 재커밋 |
| 실패한 단계부터 재실행 | 파싱 결과를 캐시해 재시도 때 OCR 생략. `ICEBERG_WRITE` 에서 실패하면 임베딩·Qdrant 를 건너뜀 |
| 단계별 로그 | `pdf.document_job_logs` (단계, 소요 시간, 오류 traceback) |
| 삭제/수정 동기화 | DAG 가 ETag 변경·삭제를 감지 → 재처리 작업 또는 `DELETE` 작업(Qdrant·Iceberg·캐시 삭제). 처리 중에 파일이 바뀌면 Worker 가 끝날 때 알아채고 다시 대기열에 넣음 |

Qdrant 와 Iceberg 는 분산 트랜잭션으로 묶지 않습니다. 각 단계가 멱등(결정적 Point ID upsert, document_id 단위 overwrite)이라 실패한 쪽만 다시 실행하면 맞춰집니다.

### 재처리 (Airflow UI ▶ Trigger DAG w/ config)

| `reprocess` | 언제 | 동작 |
| --- | --- | --- |
| `failed` | FAILED 문서를 다시 처리할 때 | INDEX 작업 생성 |
| `reembed` | `EMBEDDING_VERSION`/모델을 바꾼 뒤 | Iceberg 의 청크로 **임베딩만** 다시 (파싱 X). 새 버전 Point 를 넣고 이전 버전 Point 를 지움 |
| `reindex_all` | 파싱·청킹 설정을 바꾼 뒤 | 전체 재처리 (OCR 결과는 `PARSER_VERSION` 이 같으면 캐시 재사용) |

벡터 차원이 다른 모델로 바꾸면 같은 컬렉션에 넣을 수 없습니다. `QDRANT_COLLECTION` 을 새 이름으로 지정하고 `reembed` 하세요.

## 5. 한글 PDF 파싱

| 문제 | 대응 |
| --- | --- |
| 스캔본(이미지 PDF) | Docling OCR(`EasyOCR`, `ko,en`). 텍스트 레이어가 없는 영역만 OCR |
| 텍스트 레이어 깨짐 (HWP 변환 PDF 등에서 `(cid:123)`, `�`, 사설영역 문자, 낱자모가 나옴) | ① Docling `replace_broken_text_layer` 로 페이지 단위 대체 ② Docling 판정은 라틴 계열 패턴 위주라, 문서 단위로 깨진 글자 비율을 다시 재서 기준(`OCR_FALLBACK_BAD_RATIO`, 5%)을 넘으면 전체 페이지 OCR 로 다시 파싱하고 더 나은 쪽 사용. 결과는 `documents.ocr_mode` 에 기록 |
| NFD(자모 분리형) 한글 | 청크 텍스트·파일명·업로드 key 를 NFC 로 정규화 (macOS 에서 만든 PDF/파일명) |
| 토큰 길이 | 청크 길이를 임베딩 모델과 같은 bge-m3 토크나이저로 측정 (한국어는 글자 수 ≠ 토큰 수) |
| 표 | TableFormer 로 행/열 구조 인식 후 **Markdown 표로 직렬화**. Docling 기본(triplet `행, 열 = 값`)은 `라벨 \| 값 \| 라벨 \| 값` 형태의 서식 표(영수증·강의계획서)에서 `영수번호, 2 = 발행일자` 처럼 라벨-값 관계를 잃는다 |

알려진 한계: 자간이 넓은 PDF 에서 `가 나 다` 처럼 글자 사이에 공백이 들어가는 경우는 보정하지 않습니다. 텍스트 레이어가 "그럴듯하지만 틀린" 글자로 깨진 경우(다른 한자로 매핑 등)는 비율 검사로 잡히지 않습니다.

## 6. 설정 (환경변수)

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | 1000 / 150 | 토큰 기준. overlap 은 같은 절 안에서 잘린 경우에만 붙임 |
| `EMBEDDING_BACKEND` | `ollama` | `sentence_transformers` 면 컨테이너 안에서 계산 (CUDA 있으면 GPU) |
| `EMBEDDING_MODEL` / `EMBEDDING_VERSION` | `BAAI/bge-m3` / `1` | Point ID 와 payload 에 들어감. backend 를 바꾸면 버전도 올릴 것 |
| `EMBEDDING_BATCH_SIZE` | 16 | 임베딩 요청당 청크 수 |
| `OCR_LANGS` | `ko,en` | EasyOCR 언어 |
| `OCR_FALLBACK_BAD_RATIO` | 0.05 | 이 비율 이상 깨지면 전체 페이지 OCR 재파싱 |
| `PARSER_VERSION` / `CHUNKING_VERSION` | 자동 | 바꾸면 파싱 캐시를 새로 만듦 / Iceberg 에 기록 |
| `LEASE_SECONDS` / `HEARTBEAT_SECONDS` | 300 / 30 | 작업 선점 유지 시간 / 연장 주기 |
| `JOB_TIMEOUT_SECONDS` | 3600 | 이 시간을 넘기면 lease 연장을 멈춤 (멈춘 OCR 대비) |
| `RETRY_BACKOFF_SECONDS` | 60 | 재시도 대기 = 60 × 2ⁿ (최대 1시간) |
| `PDF_WORKER_REPLICAS` | 1 | compose 기본 Worker 수 |

DAG 쪽 설정(`PDF_PIPELINE_*`: 배치 크기 100, 최대 재시도 3, 버킷/경로 등)은 `services/airflow/dags/pdf_embedding_pipeline.py` 상단에 있습니다.

## 7. 디렉터리

```text
pdf-embedding/
├── app/
│   ├── main.py                  # Worker 루프 (선점 → 처리 → heartbeat)
│   ├── pipeline.py              # 단계 실행 (PARSING → … → ICEBERG_WRITE)
│   ├── init.py                  # 스키마·버킷·Iceberg 테이블 준비 + 시드 PDF 업로드 (pdf-embedding-init)
│   ├── upload.py                # 로컬 PDF 업로드 (시드·수동 공용, 같은 파일은 건너뜀)
│   ├── config.py                # 환경변수
│   ├── schema.sql               # pdf.* 테이블
│   ├── repositories/
│   │   └── job_repository.py    # 작업 큐 SQL (선점·lease·재시도)
│   └── services/
│       ├── storage_service.py   # SeaweedFS
│       ├── parser_service.py    # Docling + 한글 품질 검사
│       ├── chunk_service.py     # HybridChunker + overlap
│       ├── embedding_service.py # BGE-M3 (Ollama / sentence-transformers)
│       ├── qdrant_service.py
│       └── iceberg_service.py
├── scripts/download_models.py   # 빌드 시 Docling·EasyOCR·토크나이저 모델 다운로드
├── Dockerfile
├── docker-compose.yml
└── requirements.txt
```

## 8. 이 데이터를 쓰는 곳

LangGraph 에이전트(`apps/chat/backend`)가 Qdrant `documents` 를 검색합니다. payload 에 업무 메타데이터가 없어서, 에이전트가 파일명으로 RDB `public.documents`(doc_type, owner_id)와 맞춰 필터·보강합니다. 자세한 내용은 [apps/chat/backend/README.md](../../apps/chat/backend/README.md#5-저장소-연결-방식).

## 9. 다음 단계

- Iceberg 작은 파일 정리(`optimize`, `expire_snapshots`)를 주기 DAG 로 추가
- BGE-M3 sparse 벡터(FlagEmbedding) 추가 → Qdrant `sparse` 슬롯 채워서 Hybrid Search
- 적재 단계에서 `public.documents` 의 doc_type·owner_id, 영수증 금액·학기를 payload 에 넣기 → 지금은 에이전트가 질의 때 RDB 조회·정규식 파싱으로 대신함
