# Apache Iceberg (SeaweedFS + REST 카탈로그 + Trino)

플랫폼의 데이터 레이크입니다. Object Storage(SeaweedFS)에 Parquet 파일을 두고, Iceberg 가 그 파일들을 테이블(스냅샷·스키마·메타데이터)로 관리합니다. Trino 로 SQL 조회합니다.

```text
           Trino (iceberg-trino, :8081)  ◀── Airflow DAG, LangGraph /lake, DataGrip
                │
     ┌──────────┴──────────┐
     ▼                     ▼
Iceberg REST 카탈로그   SeaweedFS S3 (:8333)
 (iceberg-rest, :8181)   s3://warehouse/   ← Iceberg 데이터·메타데이터
                         s3://pdf/         ← PDF 원본 (pdf-embedding)
                         s3://pdf-artifacts/ ← PDF 파싱 캐시
```

## 1. 플랫폼에서 쓰는 테이블

| 네임스페이스 | 테이블 | 쓰는 쪽 | 읽는 쪽 |
| --- | --- | --- | --- |
| `cdc` | `cdc_public_<원본 테이블>` (예: `cdc_public_students`) | Debezium Server | Airflow `cdc_iceberg_to_consumer`, 채팅 `/lake` |
| `cdc` | `_debezium_offset_storage`, `_debezium_database_history_storage` | Debezium Server (내부 상태) | |
| `pdf` | `document_chunks` | `pdf-embedding-worker` | 재임베딩(`reembed`) 원천, Trino |

```bash
docker exec -it iceberg-trino trino --execute "show tables from iceberg.cdc"
docker exec -it iceberg-trino trino --execute "select file_name, count(*) from iceberg.pdf.document_chunks group by 1"
```

## 2. 구성 · 접속 정보

| 컨테이너 | 주소 | 용도 |
| --- | --- | --- |
| `iceberg-seaweedfs` | Master http://localhost:9333 · Volume http://localhost:8082 · Filer http://localhost:8888 · S3 http://localhost:8333 | Object Storage (S3 키 `admin` / `password`) |
| `iceberg-seaweedfs-init` | | `warehouse` 버킷 생성 (1회성, 이미 있으면 통과) |
| `iceberg-rest` | http://localhost:8181 | Iceberg REST 카탈로그 (`tabulario/iceberg-rest:1.6.0`) |
| `iceberg-trino` | http://localhost:8081 | SQL 엔진 (`trinodb/trino:484`), 카탈로그 `iceberg` |

루트에서 `make up` 으로 함께 뜹니다 (debezium compose 가 이 파일을 `include`). 이 디렉터리에서 `docker compose up -d` 로 단독 실행해 아래 실습만 해 볼 수도 있습니다.

```bash
docker exec -it iceberg-trino trino     # Trino CLI
```

> Trino 는 메모리를 많이 씁니다. Docker 메모리가 부족하면 OOM 으로 종료되고 restart 정책이 없어 다시 뜨지 않습니다. 그럴 땐 `docker start iceberg-trino`.

## 3. 직접 해 보는 Iceberg 실습

플랫폼 테이블을 건드리지 않도록 별도 `analytics` 스키마에서 합니다.

### 3.1 Iceberg 테이블 생성

```sql
CREATE SCHEMA iceberg.analytics
WITH (
    location = 's3://warehouse/analytics/'
);

CREATE TABLE iceberg.analytics.users (
    id BIGINT,
    name VARCHAR,
    age INTEGER,
    created_at TIMESTAMP(6)
)
WITH (
    format = 'PARQUET'
);
```

### 3.2 데이터 적재

```sql
INSERT INTO iceberg.analytics.users
VALUES
    (1, 'Kim', 25, TIMESTAMP '2026-12-01 10:00:00'),
    (2, 'Lee', 30, TIMESTAMP '2026-12-02 10:00:00'),
    (3, 'Park', 28, TIMESTAMP '2026-12-03 10:00:00');
```

데이터 조회:

```sql
SELECT *
FROM iceberg.analytics.users;
```

### 3.3 실제 저장 파일 확인

SeaweedFS Filer에 접속합니다.

http://localhost:8888

다음과 같은 구조로 데이터가 저장됩니다.

```text
warehouse/
└── analytics/
    └── users/
        ├── data/
        │   └── *.parquet
        └── metadata/
            ├── *.metadata.json
            ├── snap-*.avro
            └── *.avro
```

실제 데이터는 Parquet 파일로 저장되고, Iceberg는 Metadata를 통해 데이터 파일과 테이블 상태를 관리합니다.

### 3.4 Snapshot 확인

```sql
SELECT
    committed_at,
    snapshot_id,
    operation
FROM iceberg.analytics."users$snapshots"
ORDER BY committed_at;
```

INSERT, UPDATE, DELETE 작업에 따라 새로운 Snapshot이 생성되는 것을 확인할 수 있습니다.

### 3.5 Time Travel

Snapshot ID를 확인한 후 과거 데이터 조회:

```sql
SELECT *
FROM iceberg.analytics.users
FOR VERSION AS OF <snapshot_id>;
```

특정 시점의 테이블 상태를 조회할 수 있습니다.

### 3.6 Schema Evolution

```sql
ALTER TABLE iceberg.analytics.users
ADD COLUMN email VARCHAR;
```

기존 데이터 파일을 모두 다시 작성하지 않고도 테이블 스키마를 변경할 수 있습니다.

### 3.7 Metadata 확인

Iceberg가 내부적으로 관리하는 정보를 SQL로 조회할 수 있습니다.

| Metadata Table | 확인 내용             |
| -------------- | --------------------- |
| `$snapshots`   | Snapshot 목록         |
| `$history`     | Snapshot 변경 이력    |
| `$files`       | 실제 데이터 파일 정보 |
| `$manifests`   | Manifest 파일 정보    |

예시:

```sql
SELECT *
FROM iceberg.analytics."users$files";
```

### 3.8 Compaction

```sql
ALTER TABLE iceberg.analytics.users
EXECUTE optimize;
```

작은 데이터 파일을 병합하여 파일 수를 최적화합니다.

### 3.9 Snapshot Expiration

```sql
ALTER TABLE iceberg.analytics.users
EXECUTE expire_snapshots(
    retention_threshold => '7d'
);
```

보존 기간이 지난 Snapshot을 정리합니다.

## 4. REST Catalog API

Iceberg REST Catalog는 테이블의 생성, 조회 및 변경을 관리하는 인터페이스입니다.

별도의 SQL 실행 엔진이 아니라 HTTP API를 통해 Iceberg 테이블을 관리합니다.

### 설정 정보

```bash
curl http://localhost:8181/v1/config
```

### Namespace 목록

```bash
curl http://localhost:8181/v1/namespaces
```

### 테이블 목록

```bash
curl http://localhost:8181/v1/namespaces/cdc/tables
curl http://localhost:8181/v1/namespaces/pdf/tables
```

### 테이블 상세 정보

```bash
curl http://localhost:8181/v1/namespaces/cdc/tables/cdc_public_students
```

이를 통해 Trino에서 SQL을 실행하는 것과 별개로 REST API를 통한 Catalog 접근 방식을 확인할 수 있습니다.

## 5. DataGrip 연결

Trino에 JDBC로 연결하여 Iceberg 테이블을 조회할 수 있습니다.

| 항목        | 값                                  |
| ----------- | ----------------------------------- |
| Data Source | Trino                               |
| Host        | localhost                           |
| Port        | 8081                                |
| User        | admin                               |
| Password    | 없음                                |
| Database    | iceberg                             |
| JDBC URL    | jdbc:trino://localhost:8081/iceberg |

연결 후 다음 쿼리로 데이터를 확인합니다.

```sql
SELECT student_id, name, __op, __deleted
FROM iceberg.cdc.cdc_public_students;
```

## 6. 핵심 개념

| 개념                | 학습 내용                          |
| ------------------- | ---------------------------------- |
| Open Table Format   | 일반 Parquet 파일과 Iceberg의 차이 |
| Metadata            | 데이터 파일 및 테이블 상태 관리    |
| Snapshot            | 테이블 변경 이력 관리              |
| Time Travel         | 과거 시점의 데이터 조회            |
| Schema Evolution    | 데이터 재작성 없이 스키마 변경     |
| Manifest            | 데이터 파일 위치 및 통계 관리      |
| Catalog             | 테이블 등록 및 Metadata 관리       |
| Compaction          | 작은 파일 병합                     |
| Snapshot Expiration | 오래된 Snapshot 정리               |

## 7. 초기화

`make down` 은 데이터를 유지합니다. `make reset` (또는 `docker compose down -v`)은 SeaweedFS 볼륨까지 지워서 **Iceberg 테이블·PDF 원본이 모두 사라집니다.** 다시 기동하면 Debezium 이 처음부터 스냅샷하고, 시드 PDF 도 다시 올라갑니다.
