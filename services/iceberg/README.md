# Apache Iceberg Concept Lab

Apache Iceberg 기반의 데이터 레이크 테이블 관리 및 분석 환경을 구현하는 컨셉 프로젝트입니다.

PostgreSQL과 같은 RDB에서 관리하는 데이터를 분석용 데이터 저장소로 분리했을 때, Apache Iceberg가 데이터를 어떻게 관리하는지 확인하는 것을 목표로 합니다.

단순한 Parquet 파일 저장과 Iceberg 테이블 관리의 차이를 이해하고, Snapshot, Time Travel, Schema Evolution 등 Iceberg의 핵심 기능을 직접 실습합니다.

## 1. 프로젝트 목적

일반적인 RDB는 서비스 운영을 위한 트랜잭션 처리에 적합하지만, 대규모 데이터 분석 작업을 운영 데이터베이스에서 직접 수행하면 성능 및 확장성 문제가 발생할 수 있습니다.

본 프로젝트에서는 분석용 데이터 저장소를 별도로 구성하고, Apache Iceberg를 통해 데이터 파일을 테이블 단위로 관리하는 구조를 구현합니다.

### 핵심 구현 내용

- Apache Iceberg를 활용한 데이터 레이크 테이블 관리
- SeaweedFS Object Storage에 Parquet 및 Metadata 저장
- Iceberg REST Catalog를 통한 테이블 관리
- Trino를 활용한 SQL 기반 데이터 조회 및 변경
- Snapshot 기반 데이터 변경 이력 관리
- Time Travel을 통한 과거 데이터 조회
- Schema Evolution을 통한 스키마 변경
- Compaction 및 Snapshot Expiration 실습

## 2. 아키텍처

```text
                   DataGrip
                      |
                      | JDBC
                      v
                    Trino
                      |
              +-------+-------+
              |               |
              v               v
        REST Catalog      SeaweedFS
              |               |
              |               |
              +-------+-------+
                      |
                Apache Iceberg
                      |
              +-------+-------+
              |               |
              v               v
          Metadata         Data Files
          Snapshot         Parquet
          Manifest
```

### 기술 스택

| 기술                 | 역할                                         |
| -------------------- | -------------------------------------------- |
| Apache Iceberg       | 데이터 레이크 테이블 포맷 및 메타데이터 관리 |
| Iceberg REST Catalog | Iceberg 테이블 및 Metadata 관리              |
| SeaweedFS            | Parquet 및 Metadata 파일 저장                |
| Trino                | Iceberg 테이블 SQL 조회 및 변경              |
| DataGrip             | SQL 클라이언트                               |
| Docker Compose       | 개발 환경 구성                               |

## 3. 실행 방법

### 사전 요구사항

- Docker Desktop
- Docker Compose
- AWS CLI (SeaweedFS S3 Bucket 생성용)
- DataGrip (선택 사항)

### 3.1 프로젝트 실행

```bash
cd iceberg-lab
docker compose up -d
```

컨테이너 상태 확인:

```bash
docker compose ps
```

로그 확인:

```bash
docker compose logs -f
```

### 3.2 접속 정보

| 서비스               | 주소                  | 용도                |
| -------------------- | --------------------- | ------------------- |
| SeaweedFS Master     | http://localhost:9333 | Storage 관리        |
| SeaweedFS Volume     | http://localhost:8082 | Volume 관리         |
| SeaweedFS Filer      | http://localhost:8888 | 파일 저장 상태 확인 |
| SeaweedFS S3         | http://localhost:8333 | S3 API              |
| Iceberg REST Catalog | http://localhost:8181 | Catalog API         |
| Trino                | http://localhost:8081 | SQL Query Engine    |

### 3.3 SeaweedFS Bucket 생성

`warehouse` Bucket은 `seaweedfs-init` 컨테이너가 기동 시 자동으로 생성합니다. 아래는 수동으로 생성하거나 확인할 때 사용하는 방법입니다.

```bash
export AWS_ACCESS_KEY_ID=admin
export AWS_SECRET_ACCESS_KEY=password
export AWS_DEFAULT_REGION=us-east-1

aws --endpoint-url http://localhost:8333 \
  s3 mb s3://warehouse
```

Bucket 확인:

```bash
aws --endpoint-url http://localhost:8333 s3 ls
```

### 3.4 Trino 접속

```bash
docker exec -it iceberg-trino trino
```

Catalog 확인:

```sql
SHOW CATALOGS;
```

예상 결과:

```text
iceberg
system
```

## 4. 핵심 기능 확인

프로젝트의 목적을 이해하기 위해 아래 순서대로 실습합니다.

### 4.1 Iceberg 테이블 생성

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

### 4.2 데이터 적재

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

### 4.3 실제 저장 파일 확인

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

### 4.4 Snapshot 확인

```sql
SELECT
    committed_at,
    snapshot_id,
    operation
FROM iceberg.analytics."users$snapshots"
ORDER BY committed_at;
```

INSERT, UPDATE, DELETE 작업에 따라 새로운 Snapshot이 생성되는 것을 확인할 수 있습니다.

### 4.5 Time Travel

Snapshot ID를 확인한 후 과거 데이터 조회:

```sql
SELECT *
FROM iceberg.analytics.users
FOR VERSION AS OF <snapshot_id>;
```

특정 시점의 테이블 상태를 조회할 수 있습니다.

### 4.6 Schema Evolution

```sql
ALTER TABLE iceberg.analytics.users
ADD COLUMN email VARCHAR;
```

기존 데이터 파일을 모두 다시 작성하지 않고도 테이블 스키마를 변경할 수 있습니다.

### 4.7 Metadata 확인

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

### 4.8 Compaction

```sql
ALTER TABLE iceberg.analytics.users
EXECUTE optimize;
```

작은 데이터 파일을 병합하여 파일 수를 최적화합니다.

### 4.9 Snapshot Expiration

```sql
ALTER TABLE iceberg.analytics.users
EXECUTE expire_snapshots(
    retention_threshold => '7d'
);
```

보존 기간이 지난 Snapshot을 정리합니다.

## 5. REST Catalog API 확인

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
curl http://localhost:8181/v1/namespaces/analytics/tables
```

### 테이블 상세 정보

```bash
curl http://localhost:8181/v1/namespaces/analytics/tables/users
```

이를 통해 Trino에서 SQL을 실행하는 것과 별개로 REST API를 통한 Catalog 접근 방식을 확인할 수 있습니다.

## 6. DataGrip 연결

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
SELECT *
FROM iceberg.analytics.users;
```

## 7. 핵심 학습 포인트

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

## 8. 데이터 플랫폼 확장 방향

현재 프로젝트는 Iceberg의 핵심 기능과 저장 구조를 이해하기 위한 기본 컨셉 구현입니다.

향후 CDC 기반 데이터 적재 구조로 확장할 수 있습니다.

```text
PostgreSQL
    |
    | WAL
    v
Debezium
    |
    | CDC Events
    v
Debezium Server
    |
    | Iceberg Sink
    v
Apache Iceberg
    |
    +------------------+
    |                  |
    v                  v
REST Catalog       SeaweedFS
                       |
                       v
                    Trino
                       |
                       v
                   DataGrip
```

확장 목표:

- PostgreSQL 변경사항을 Debezium으로 수집
- CDC 이벤트를 Iceberg 테이블에 반영
- Primary Key 기반 Upsert 처리
- 변경 이벤트 누적 및 최신 상태 테이블 구성
- Trino를 통한 분석 데이터 조회
- Snapshot 기반 데이터 변경 이력 확인

※ CDC 연동은 현재 구현 범위에 포함되지 않으며 향후 확장 과제입니다.

## 9. 종료 및 초기화

컨테이너 종료:

```bash
docker compose down
```

데이터까지 삭제하고 초기화:

```bash
docker compose down -v
```

`-v` 옵션은 SeaweedFS에 저장된 데이터까지 삭제하므로 주의해야 합니다.

---

## 핵심 요약

이 프로젝트는 Apache Iceberg를 활용하여 Object Storage에 저장된 데이터 파일을 테이블 형태로 관리하고, Snapshot 및 Metadata 기반으로 데이터의 변경 이력을 관리하는 방법을 보여줍니다.

**PostgreSQL과 같은 운영 데이터베이스의 데이터를 분석용 데이터 레이크로 분리했을 때, Apache Iceberg가 어떤 역할을 하는지 이해하는 것이 핵심입니다.**
