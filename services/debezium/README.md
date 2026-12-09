# Debezium Server CDC → Iceberg

원본 업무 DB(PostgreSQL)의 변경분을 **Kafka 없이** Debezium Server(단독 실행)로 읽어서 Apache Iceberg 테이블에 바로 씁니다.
원본 DB 에는 ○○대학교 데모 데이터(학생·교수·과목·기숙사·등록금·장학금·문서 등록부)가 시드로 들어 있습니다.

```text
cdc-postgres-main ──WAL(pgoutput)──> Debezium Server ──Iceberg sink──> Iceberg REST 카탈로그 + SeaweedFS
 (wal_level=logical)               (debezium-server-iceberg)          iceberg.cdc.cdc_public_<테이블>
                                                                                │
                                                       Airflow cdc_iceberg_to_consumer (마스킹)
                                                                                ▼
                                                                       postgres-consumer
```

- 이 compose 는 `../iceberg/docker-compose.yml` 을 `include` 합니다. Iceberg 없이는 동작하지 않습니다.
- Iceberg sink 는 Debezium 본가가 아니라 커뮤니티 프로젝트 [`memiiso/debezium-server-iceberg`](https://github.com/memiiso/debezium-server-iceberg) 이미지(`1.3.0.final`)를 씁니다.

## 1. 구성

| 컨테이너 | 이미지 | 역할 |
| --- | --- | --- |
| `cdc-postgres-main` | `postgres:16` | 원본 DB. `wal_level=logical`, 호스트 포트 5432 |
| `cdc-debezium` | `ghcr.io/memiiso/debezium-server-iceberg:1.3.0.final` | `public` 스키마 전체를 Iceberg `cdc` 네임스페이스로 복제 |

원본 DB 접속: `postgres / postgres`, DB `postgres`

```bash
docker exec -it cdc-postgres-main psql -U postgres -d postgres
```

### 시드 데이터 (`init/`, 컨테이너 최초 기동 시 1회 실행)

| 파일 | 내용 |
| --- | --- |
| `01_init.sql` | `public.users` (CDC 동작 확인용 1건) |
| `02_university_schema.sql` | 대학교 데모 스키마 12개 테이블: `colleges`, `departments`, `professors`, `students`, `courses`, `course_offerings`, `enrollments`, `dormitories`, `dorm_assignments`, `tuition_payments`, `scholarships`, `documents`(PDF 등록부) |
| `03_university_seed.sql` | 시드 값. `resident_no`, `phone` 은 마스킹 데모용 **가짜 개인정보** |

`init/` 는 볼륨이 비어 있을 때만 실행됩니다. 시드를 바꿨다면 `make reset` 으로 다시 만듭니다.

## 2. 설정 요약 (`conf/application.properties`)

| 항목 | 값 | 의미 |
| --- | --- | --- |
| `source.schema.include.list` | `public` | public 스키마 전체 테이블 |
| `sink.iceberg.table-namespace` | `cdc` | Iceberg 테이블 이름: `cdc.cdc_public_<테이블>` (topic prefix `cdc` + 스키마 + 테이블) |
| `sink.iceberg.upsert` / `upsert-keep-deletes` | `true` / `true` | PK 당 최신 행 1개만 유지. 삭제된 행은 `__deleted='true'` 로 남김 |
| `sink.iceberg.allow-field-addition` | `true` | 원본에 컬럼이 생기면 Iceberg 스키마도 늘어남 |
| `transforms.unwrap.add.fields` | `op,table,source.ts_ns,db` | 메타 컬럼 `__op`, `__table`, `__source_ts_ns`, `__db` 추가 |
| offset / schema history 저장소 | Iceberg 테이블 `_debezium_offset_storage`, `_debezium_database_history_storage` | 재시작해도 마지막 LSN 부터 이어서 읽음 |

메타 컬럼 의미와 consumer 로 옮기는 방식은 [services/airflow/README.md](../airflow/README.md#2-1-cdc-동기화-cdc_iceberg_to_consumer-dag) 를 참고하세요.

## 3. 동작 확인

```bash
# 1) 원본에 변경 만들기 (INSERT / UPDATE / DELETE)
docker exec -i cdc-postgres-main psql -U postgres -d postgres < services/debezium/scripts/test-cdc.sql

# 2) Iceberg 에 반영됐는지 확인
docker exec -it iceberg-trino trino --execute \
  "select id, name, email, __op, __deleted from iceberg.cdc.cdc_public_users"

# 3) Debezium 로그
make logs s=debezium-server
```

| `__op` | 의미 |
| --- | --- |
| `r` | 초기 스냅샷 |
| `c` | INSERT |
| `u` | UPDATE |
| `d` | DELETE (`__deleted='true'`) |

Replication Slot 확인:

```sql
SELECT slot_name, plugin, active, restart_lsn, confirmed_flush_lsn FROM pg_replication_slots;
```

> **주의:** Debezium 을 오래 멈춰 두면 Slot 이 WAL 을 붙잡고 있어서 원본 DB 디스크가 계속 늘어납니다. 오래 쓰지 않을 때는 `make down` 으로 함께 내리세요.

## 4. 디렉터리

```text
debezium/
├── docker-compose.yml          # 원본 Postgres + Debezium Server (iceberg compose include)
├── conf/application.properties # Source / Sink / 변환 설정
├── init/                       # 원본 DB 시드 (최초 기동 시 1회)
└── scripts/test-cdc.sql        # INSERT/UPDATE/DELETE + Slot 확인
```
