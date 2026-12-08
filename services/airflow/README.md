# Apache Airflow - ETL Pipeline

Apache Airflow를 활용한 데이터 파이프라인 오케스트레이션(Workflow Orchestration) 실습 프로젝트입니다.

PostgreSQL에 저장된 데이터를 추출하고, Python을 이용해 정제 및 Parquet 형식으로 변환한 뒤 SeaweedFS(Object Storage)에 적재하는 ETL 파이프라인을 구현합니다.

Airflow의 DAG, Task, TaskGroup, XCom, Retry, Data Interval 등의 핵심 개념을 학습하고, 실제 데이터 플랫폼에서 배치 작업을 자동화하는 방식을 이해하는 것이 목적입니다.

## 1. 프로젝트 개요

### 핵심 목표

- Apache Airflow를 활용한 데이터 파이프라인 자동화
- DAG 및 Task 기반의 작업 흐름 정의
- PostgreSQL 데이터 추출 및 Python 기반 데이터 변환
- Parquet 파일 생성 및 SeaweedFS 적재
- 데이터 검증(Data Quality) 및 작업 실패 시 재시도
- Data Interval을 활용한 날짜별 데이터 처리

### 구현 아키텍처

```text
                  Apache Airflow
                        │
                        ▼
                 Daily Orders ETL
                        │
                        ▼
                 ┌──────────────┐
                 │  PostgreSQL  │
                 │  Source Data │
                 └──────┬───────┘
                        │
                     Extract
                        │
                        ▼
                 ┌──────────────┐
                 │    Python    │
                 │  Transform   │
                 └──────┬───────┘
                        │
                  Parquet 변환
                        │
                        ▼
                 ┌──────────────┐
                 │ Data Quality │
                 │    Check     │
                 └──────┬───────┘
                        │
                        ▼
                 ┌──────────────┐
                 │  SeaweedFS   │
                 │ Object Store │
                 └──────────────┘
```

### 기술 스택

| 구분                   | 기술                     | 역할                       |
| ---------------------- | ------------------------ | -------------------------- |
| Workflow Orchestration | Apache Airflow 3.x       | 데이터 파이프라인 관리     |
| Container              | Docker Compose           | 실행 환경 구성             |
| Database               | PostgreSQL               | 원천 데이터 저장           |
| Processing             | Python                   | 데이터 추출 및 변환        |
| Columnar Format        | Apache Parquet / PyArrow | 컬럼 기반 데이터 파일 생성 |
| Object Storage         | SeaweedFS                | 변환된 데이터 저장         |
| Storage Protocol       | S3 API                   | Object Storage 접근        |

## 2. 실행 방법

### 사전 요구 사항

- Docker Desktop
- Docker Compose

### 2-1. 프로젝트 실행

```bash
# 프로젝트 디렉터리 이동
cd airflow

# Airflow 초기화
docker compose up airflow-init

# 이미지 빌드
docker compose build

# 전체 서비스 실행
docker compose up -d
```

### 2-2. 실행 상태 확인

```bash
docker compose ps
```

### 2-3. Airflow Web UI 접속

브라우저에서 다음 주소로 접속합니다.

http://localhost:8080

기본 로그인 정보:

| 항목     | 값      |
| -------- | ------- |
| ID       | airflow |
| Password | airflow |

## 3. 핵심 기능 확인

이 프로젝트에서 구현한 ETL 파이프라인을 직접 확인할 수 있습니다.

### 3-1. Airflow DAG 확인

Airflow Web UI에서 다음 DAG를 확인합니다.

```text
hello_world
```

DAG를 활성화하고 `Trigger DAG` 버튼을 클릭하면 파이프라인이 실행됩니다.

### 3-2. 데이터 처리 흐름 확인

Graph View에서 다음 작업의 실행 순서와 상태를 확인할 수 있습니다.

```text
extract     SUCCESS
    │
    ▼
transform   SUCCESS
    │
    ▼
load        SUCCESS
```

DAG 가 실행된다는 컨셉만 볼 수 있고 다른 DAG 를 만들어 해볼 수 있습니다.

## 4. 주요 실습 개념

| 개념          | 설명                                               |
| ------------- | -------------------------------------------------- |
| DAG           | 작업 간 의존성과 실행 순서 정의                    |
| Task          | 실제 실행되는 개별 작업                            |
| TaskGroup     | 여러 Task를 논리적으로 그룹화                      |
| TaskFlow API  | Python 데코레이터 기반 Task 정의                   |
| XCom          | Task 간 데이터 전달                                |
| Retry         | Task 실패 시 자동 재시도                           |
| Data Interval | DAG가 처리해야 하는 데이터 시간 범위               |
| Idempotency   | 동일한 작업을 반복해도 결과가 중복되지 않도록 설계 |
| Data Quality  | 적재 전 데이터 유효성 검증                         |

### 4-1. CDC 동기화 (`cdc_iceberg_to_consumer` DAG)

Debezium이 Iceberg에 쌓아 둔 원본 DB 변경분을 **5분마다** 읽어서, 개인정보를 마스킹한 뒤 consumer DB에 반영합니다. Web UI의 `Trigger` 버튼으로 바로 실행할 수도 있습니다.

```text
cdc-postgres-main ──Debezium──> Iceberg (iceberg.cdc.cdc_public_*) ──[이 DAG]──> postgres-consumer
                                원본 그대로                     extract → mask_pii → load   마스킹된 사본
```

```text
list_tables ──> extract[테이블] ──> mask_pii[테이블] ──> load[테이블]   # 테이블 1개 = 매핑 태스크 1개
```

| Task          | 하는 일                                                                                                                            |
| ------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `list_tables` | Trino `information_schema` 에서 `cdc_public_*` 테이블과 컬럼 타입을, Iceberg REST 카탈로그에서 PK(identifier field)를 읽습니다.     |
| `extract`     | Trino로 테이블을 읽고 PK마다 최신 행 1개만 남깁니다(`__source_ts_ns` 기준). 삭제 표시된 행은 "지울 PK 목록"으로 따로 모읍니다.      |
| `mask_pii`    | **데이터 처리 단계.** `pii_masking.mask_rows()` 로 `resident_no`, `phone` 을 마스킹합니다. 이름은 그대로 둡니다 (아래 4-2).        |
| `load`        | consumer에 테이블이 없으면 만들고, 새 컬럼이 생겼으면 `ALTER TABLE ADD COLUMN` 으로 따라갑니다. 그 뒤 PK 기준 upsert와 삭제를 합니다. |

**Iceberg 테이블의 메타 컬럼** (Debezium sink: `upsert=true`, `upsert-keep-deletes=true`)

| 컬럼             | 의미                                                    |
| ---------------- | ------------------------------------------------------- |
| `__op`           | `r` 초기 스냅샷 / `c` INSERT / `u` UPDATE / `d` DELETE  |
| `__deleted`      | `'true'` 이면 원본에서 삭제된 행 (행이 사라지지 않고 남음) |
| `__source_ts_ns` | 원본 DB에서 변경이 일어난 시각(ns)                      |
| `__table`, `__db`| 원본 테이블 / DB 이름                                   |

- `__` 로 시작하는 메타 컬럼은 consumer로 옮기지 않습니다. consumer 테이블 이름은 접두사를 뗀 원본 이름입니다(`cdc_public_students` → `students`).
- **PK가 없는 테이블**은 upsert 기준이 없으므로 매번 **전체 교체**(TRUNCATE 후 INSERT)합니다.
- 컬럼 삭제나 타입 변경은 자동으로 따라가지 않습니다. 데이터가 사라질 수 있어 사람이 판단해야 합니다.
- 매 실행마다 테이블 전체를 읽습니다. 데모 데이터가 작아서 증분 관리보다 단순하고, 여러 번 실행해도 결과가 같습니다. 데이터가 커지면 `__source_ts_ns` 를 워터마크로 쓰는 증분 방식으로 바꾸면 됩니다.
- Trino 메모리가 작아서 `extract` 는 동시에 2개까지만 실행합니다(`max_active_tis_per_dag=2`).
- 접속 정보: consumer는 `AIRFLOW_CONN_CONSUMER_DB` 환경변수가 있으면 그 값을 쓰고, 없으면 `postgresql://admin:password123@postgres-consumer:5432/consumer` 로 접속합니다. Trino와 Iceberg REST 주소는 `CDC_SYNC_TRINO_URL`, `CDC_SYNC_ICEBERG_REST_URL` 로 바꿀 수 있습니다.
- 이미지에 trino 파이썬 클라이언트가 없어서 Trino REST API(`/v1/statement`)를 `requests` 로 직접 호출합니다.

결과 확인:

```bash
docker exec postgres-consumer psql -U admin -d consumer -c "select student_id, name, resident_no, phone from students limit 3"
#  student_id |  name  |  resident_no   |     phone
# ------------+--------+----------------+---------------
#  S2022015   | 홍길동 | 031227-3****** | 010-****-5750
```

### 4-2. 개인정보 마스킹 (데이터 처리 단계)

Iceberg → consumer 동기화 DAG(`cdc_iceberg_to_consumer`)의 `mask_pii` 태스크가 적재 직전에 `dags/pii_masking.py` 로 개인정보를 마스킹합니다. 마스킹을 별도 태스크로 두어 DAG 그래프에서 데이터 처리 단계가 보이게 하는 것이 목적입니다.

- **이름(`name`)은 마스킹하지 않습니다.** 챗봇이 이름으로 사람을 찾아야 하기 때문입니다.
- 마스킹 대상은 테이블이 아니라 **컬럼 이름**으로 정합니다(`PII_COLUMN_RULES`). 어떤 테이블이든 아래 컬럼이 있으면 마스킹합니다.

| 컬럼          | 원본             | 마스킹 결과      |
| ------------- | ---------------- | ---------------- |
| `resident_no` | `040312-3123456` | `040312-3******` |
| `phone`       | `010-1234-5678`  | `010-****-5678`  |

- 현재 시드에서 이 컬럼이 있는 테이블: `students`, `professors`, `users` (값은 모두 가짜)
- 대상 컬럼을 늘리려면 `PII_COLUMN_RULES` 에 `컬럼명: 마스킹 함수` 를 추가합니다.
- `NULL`/빈 값과 이미 마스킹된 값(`*` 포함)은 그대로 둡니다. 같은 행을 여러 번 처리해도 결과가 같습니다.

DAG 의 `@task` 에서 호출하는 방법:

```python
from pii_masking import mask_rows

rows = mask_rows(table_name, rows)  # rows: list[dict], 새 list 를 돌려줌
```


### 4-3. PDF 임베딩 파이프라인 (`pdf_embedding_pipeline` DAG)

SeaweedFS `s3://pdf/` 에 올라온 PDF를 **2분마다** 확인해 PostgreSQL 작업 큐(`consumer` DB의 `pdf` 스키마)에 등록합니다. **파싱·임베딩은 Airflow가 하지 않고** `pdf-embedding-worker` 컨테이너들이 큐에서 작업을 가져가 처리합니다 (Docling 한국어 OCR → 청킹 → BGE-M3 → Qdrant `documents` + Iceberg `pdf.document_chunks`).

> 📄 **Worker·테이블·재처리·한글 파싱 상세: [services/pdf-embedding/README.md](../pdf-embedding/README.md)**

```text
scan_storage ──> register_batch[배치] ──┐
     └─────────> sync_deletions ───────┴──> requeue_jobs ──> report_status
```

| Task | 하는 일 |
| --- | --- |
| `scan_storage` | 버킷 목록을 임시 테이블에 COPY 해서 DB와 비교 → 신규/변경(ETag)/삭제 파일을 찾고, 신규·변경을 100개씩 배치로 나눔 |
| `register_batch` | **배치 1개 = 태스크 1개** (PDF 1개 = 태스크 1개가 아님). SHA-256 계산 → `pdf.documents` 등록(같은 내용이면 `DUPLICATE`) → `pdf.document_jobs` 작업 생성 |
| `sync_deletions` | 버킷에서 사라진 문서를 `DELETED` 로 바꾸고 삭제 작업(Qdrant·Iceberg 정리) 생성 |
| `requeue_jobs` | 수동 실행 옵션 `reprocess`: `failed`(실패 재처리) / `reembed`(임베딩 모델 변경 후) / `reindex_all` |
| `report_status` | 문서·작업 상태, 살아 있는 Worker, 최근 실패를 로그로 출력. 대기 작업이 있는데 Worker 가 없으면 경고 |

- 처리량은 Worker 수로 늘립니다: `docker compose up -d --scale pdf-embedding-worker=3`
- Worker 가 죽으면 lease(5분)가 만료된 뒤 다른 Worker 가 이어받고, 실패한 작업은 backoff 후 최대 3번 재시도합니다.
- 접속 정보·배치 크기는 `PDF_PIPELINE_*` 환경변수로 바꿀 수 있습니다 (기본값은 DAG 파일 상단).

## 5. 프로젝트 디렉터리 구조

```text
airflow/
├── dags/
│   ├── hello_world.py
│   ├── cdc_iceberg_to_consumer.py  # Iceberg → 마스킹 → consumer 동기화
│   ├── pii_masking.py              # 개인정보 마스킹 (컬럼 이름 기준)
│   └── pdf_embedding_pipeline.py   # PDF 탐색·등록·작업 생성 (처리는 services/pdf-embedding Worker)
│
├── logs/
├── plugins/
├── config/
│
├── docker-compose.yaml
└── .env
```

## 6. 프로젝트의 의의

이 프로젝트는 Apache Airflow를 활용해 데이터 파이프라인을 자동화하고 관리하는 기본적인 구조를 구현하는 데 목적이 있습니다.

단순히 데이터를 이동하는 것뿐만 아니라 다음과 같은 데이터 엔지니어링 개념을 확인할 수 있습니다.

- Workflow Orchestration
- 배치 데이터 처리
- 데이터 품질 검증
- 작업 실패 및 재시도 관리
- 날짜별 데이터 파티셔닝

향후 Apache Iceberg와 연계하여 Parquet 파일을 테이블로 관리하고, Trino를 통해 SQL 기반으로 데이터를 조회하는 데이터 레이크하우스 파이프라인으로 확장할 수 있습니다.

## 7. 향후 확장 계획

- [ ] Dynamic Task Mapping을 통한 다중 테이블 처리
- [ ] Incremental ETL을 통한 변경 데이터 처리
- [ ] Sensor를 활용한 외부 데이터 생성 감지
- [ ] Failure Callback 및 작업 실패 알림
- [ ] Apache Iceberg 테이블 적재
- [ ] Trino를 통한 적재 데이터 조회
- [ ] Airflow Backfill을 활용한 과거 데이터 재처리
