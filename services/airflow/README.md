# Apache Airflow

플랫폼의 배치 오케스트레이션을 맡습니다. 데이터를 직접 무겁게 처리하기보다 **언제·무엇을 처리할지** 정하고, 상태를 기록합니다.

| DAG | 주기 | 하는 일 |
| --- | --- | --- |
| `cdc_iceberg_to_consumer` | 5분 | Debezium 이 Iceberg 에 쌓은 원본 DB 를 읽어 개인정보를 마스킹한 뒤 consumer DB 에 반영 |
| `pdf_embedding_pipeline` | 2분 | SeaweedFS 의 PDF 를 찾아 작업 큐에 등록 (파싱·임베딩은 `pdf-embedding-worker`) |

- Airflow 3.4 (`apache/airflow:3.4.0`), CeleryExecutor + Redis, 메타 DB 는 `airflow-postgres`
- 두 DAG 는 켜진 상태로 등록됩니다 (`is_paused_upon_creation=False`). Airflow 예제 DAG 는 싣지 않습니다 (`AIRFLOW__CORE__LOAD_EXAMPLES=false`).

## 1. 실행

루트에서 전체 플랫폼과 함께 띄웁니다. 두 DAG 가 Trino·Iceberg·consumer DB·SeaweedFS 를 쓰기 때문에 Airflow 만 단독으로 띄우면 DAG 가 실패합니다.

```bash
make up                                   # 루트에서. airflow-init → 나머지 컴포넌트 순서로 기동
make logs s=airflow-scheduler
```

| 항목 | 값 |
| --- | --- |
| Web UI | http://localhost:8080 |
| 계정 | airflow / airflow |

CLI 가 필요하면 `docker compose exec airflow-scheduler airflow dags list` 처럼 컨테이너 안에서 실행합니다.

## 2. DAG 상세

### 2-1. CDC 동기화 (`cdc_iceberg_to_consumer` DAG)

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
| `mask_pii`    | **데이터 처리 단계.** `pii_masking.mask_rows()` 로 `resident_no`, `phone` 을 마스킹합니다. 이름은 그대로 둡니다 (아래 2-2).        |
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

### 2-2. 개인정보 마스킹 (데이터 처리 단계)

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

### 2-3. PDF 임베딩 파이프라인 (`pdf_embedding_pipeline` DAG)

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

## 3. 디렉터리 구조

```text
airflow/
├── dags/
│   ├── cdc_iceberg_to_consumer.py  # Iceberg → 마스킹 → consumer 동기화
│   ├── pii_masking.py              # 개인정보 마스킹 (컬럼 이름 기준, 순수 함수)
│   └── pdf_embedding_pipeline.py   # PDF 탐색·등록·작업 생성 (처리는 services/pdf-embedding Worker)
├── config/airflow.cfg
├── plugins/
├── logs/                           # 런타임 로그 (git 제외)
├── docker-compose.yaml             # 공식 compose 기반 (CeleryExecutor)
└── .env                            # AIRFLOW_UID
```

## 4. 다음 단계

- [ ] CDC 동기화를 `__source_ts_ns` 워터마크 기반 증분 처리로 전환 (지금은 매번 전체 읽기)
- [ ] 실패 콜백 · 알림
- [ ] Iceberg 테이블 정리(`optimize`, `expire_snapshots`) 주기 DAG
