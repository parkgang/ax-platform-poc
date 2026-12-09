# PostgreSQL consumer

서비스(챗봇·API)가 읽는 **업무용 DB** 입니다. 원본 DB(`cdc-postgres-main`)를 직접 조회하지 않고, CDC 로 복제·마스킹된 사본을 이 DB 에서 읽습니다. PDF 파이프라인의 작업 큐도 같은 DB 의 별도 스키마에 둡니다.

```text
cdc-postgres-main ─Debezium─> Iceberg ─Airflow(마스킹)─> postgres-consumer.public.*   ← LangGraph 에이전트 (RDB 조회)
                                                          postgres-consumer.pdf.*      ← Airflow DAG / pdf-embedding-worker
```

## 1. 접속 정보

| 항목 | 값 |
| --- | --- |
| 컨테이너 | `postgres-consumer` (`postgres:18`) |
| Host / Port | localhost / **5433** (원본 DB 가 5432 를 씀) |
| Database | `consumer` |
| User / Password | `admin` / `password123` |
| 컨테이너 내부 주소 | `postgres-consumer:5432` |

```bash
docker exec -it postgres-consumer psql -U admin -d consumer
```

## 2. 스키마

| 스키마 | 테이블 | 만드는 쪽 | 내용 |
| --- | --- | --- | --- |
| `public` | `students`, `professors`, `courses`, `course_offerings`, `enrollments`, `dormitories`, `dorm_assignments`, `tuition_payments`, `scholarships`, `documents`, `colleges`, `departments`, `users` | Airflow `cdc_iceberg_to_consumer` | 원본 DB 복제본. 테이블이 없으면 DAG 가 만들고, 컬럼이 늘면 따라 추가함. `resident_no`·`phone` 은 마스킹됨 |
| `pdf` | `documents`, `document_jobs`, `document_job_logs`, `workers` | `pdf-embedding-init` (`services/pdf-embedding/app/schema.sql`) | PDF 메타데이터·작업 큐·처리 로그·Worker 상태 |

- `public` 테이블은 DAG 가 처음 돌 때 생깁니다. 기동 직후 비어 있으면 Airflow 에서 `cdc_iceberg_to_consumer` 실행 기록을 확인하세요.
- `public.documents`(원본의 PDF 등록부: doc_type, owner_id)와 `pdf.documents`(파이프라인 처리 상태)는 이름만 같고 다른 테이블입니다. 그래서 파이프라인을 `pdf` 스키마로 분리했습니다.

```sql
-- 마스킹 확인
SELECT student_id, name, resident_no, phone FROM students LIMIT 3;
-- PDF 처리 현황
SELECT status, count(*) FROM pdf.documents GROUP BY 1;
```

## 3. 데이터 초기화

데이터는 Docker 볼륨 `postgres_consumer_data` 에 있습니다. `make down` 해도 남고, `make reset` 하면 지워집니다. 지운 뒤 다시 기동하면 DAG 가 Iceberg 에서 다시 채우고, `pdf-embedding-init` 이 `pdf` 스키마를 다시 만듭니다.
