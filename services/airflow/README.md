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

### 4-3. PDF 임베딩 적재 (`pdf_ingest` DAG)

SeaweedFS `s3://docs/incoming/` 에 올라온 PDF를 **1분마다 확인**해 **Docling(OCR) → 청킹 → bge-m3 임베딩 → Qdrant** 로 적재합니다. 처리가 끝나면 `processed/`, 실패하면 `failed/` 로 옮깁니다.

> 📄 **자세한 설명: [docs/pdf_ingest.md](docs/pdf_ingest.md)** (주기·태스크·Pool 관계, 처리 속도 조절, 실패 처리, 실행 방법)

헷갈리기 쉬운 세 가지 설정:

| 설정 | 정하는 것 | 값 |
| --- | --- | --- |
| `schedule` | `incoming/` 을 **확인**하는 간격 (1분에 1개 처리가 아님) | 1분 |
| Pool `pdf_ocr` | 동시에 **처리**하는 파일 수 (태스크 1개 ≈ 메모리 1.5GB). UI에서 조절 | 1 |
| `max_active_runs` | 동시에 도는 DAG 실행 수 (올리면 중복 처리 발생) | 1 고정 |

한 번 실행되면 `incoming/` 의 파일 **전부**가 태스크(파일 1개 = 태스크 1개)로 만들어지고, Pool 슬롯 수만큼씩 독립적으로 처리됩니다.

## 5. 프로젝트 디렉터리 구조

```text
airflow/
├── dags/
│   ├── hello_world.py
│   └── pdf_ingest.py       # PDF → Qdrant 임베딩 적재
├── docs/
│   └── pdf_ingest.md       # pdf_ingest DAG 상세 설명
├── scripts/
│   └── download_models.py  # 이미지 빌드 시 OCR/레이아웃 모델 다운로드
│
├── logs/
├── plugins/
├── config/
│
├── Dockerfile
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
