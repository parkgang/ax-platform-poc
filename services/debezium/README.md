# PostgreSQL + Debezium Server CDC (Without Kafka)

Kafka / Kafka Connect 클러스터 없이 **Docker + PostgreSQL + Debezium Server(단독 실행)** 조합만으로 CDC(Change Data Capture)의 핵심 개념을 눈으로 확인하기 위한 실습 프로젝트입니다.

---

## 1. 아키텍처 및 동작 원리

```text
┌─────────────────────────┐      WAL (pgoutput)      ┌───────────────────────────┐      HTTP POST (JSON)      ┌────────────────────────┐
│   PostgreSQL 16         │ ───────────────────────▶ │   Debezium Server         │ ─────────────────────────▶ │  Webhook Echo Server   │
│   wal_level = logical   │   Replication Slot       │   (Quarkus Standalone)    │                            │  (로그로 이벤트 확인)  │
└─────────────────────────┘                          └─────────────┬─────────────┘                            └────────────────────────┘
                                                                   │
                                                                   ▼
                                                      /debezium/data/offsets.dat
                                                      (마지막으로 읽은 LSN 저장)
```

1. **PostgreSQL (`wal_level=logical`)**: 데이터 변경 사항을 WAL(Write-Ahead Log)에 논리적 변경 단위로 기록하고, `pgoutput` 플러그인을 통해 외부로 스트리밍합니다.
2. **Debezium Server (`quay.io/debezium/server`)**: Kafka Connect 없이 독립 실행되는 Quarkus 애플리케이션입니다.
   - 시작 직후 감시 대상 테이블(`public.users`)의 기존 데이터를 **초기 스냅샷(`op: "r"`)** 으로 읽습니다.
   - 이후 WAL 스트림을 실시간으로 구독해 `INSERT`/`UPDATE`/`DELETE` 이벤트를 캡처합니다.
   - Kafka 토픽 대신 로컬 파일(`/debezium/data/offsets.dat`)에 마지막으로 처리한 WAL 위치(LSN)를 저장합니다.
3. **HTTP Sink (`mendhak/http-https-echo`)**: 별도 메시지 브로커를 띄우지 않고, 전달되는 CDC JSON 페이로드를 컨테이너 로그로 즉시 확인합니다.

---

## 2. 디렉터리 구조

```text
debezium-lab/
├── docker-compose.yml          # PostgreSQL, Echo 서버, Debezium Server 구성
├── conf/
│   └── application.properties  # Debezium Source / Format / Sink 설정 (/debezium/config로 마운트)
├── init/
│   └── 01_init.sql             # 초기 테이블(public.users) 및 시드 데이터 1건
├── scripts/
│   └── test-cdc.sql            # INSERT/UPDATE/DELETE 및 Slot 확인용 SQL 모음
└── README.md                   # 개념 및 실습 가이드
```

> **포트 안내:** 기존 로컬 `5432` 포트(예: 다른 PostgreSQL 컨테이너)와 충돌하지 않도록 호스트 포트는 `5432:5432`로 매핑되어 있습니다. 컨테이너 간 내부 통신은 `postgres:5432`를 사용합니다.

---

## 3. 빠른 시작

### 1) 컨테이너 실행

```bash
docker compose up -d
```

### 2) 실시간 CDC 이벤트 로그 모니터링

새 터미널을 열어 Echo 서버 로그를 봅니다. 최초 기동 시 `init/01_init.sql`로 넣은 `'alice'` 데이터의 **초기 스냅샷 이벤트(`"op": "r"`)** 가 바로 찍힙니다.

```bash
docker logs -f cdc-echo
```

(필요시 Debezium Server 동작 로그 확인)

```bash
docker logs -f cdc-debezium
```

### 3) SQL 변경 작업으로 CDC 이벤트 발생시키기

`psql`로 접속해 직접 쿼리를 실행하거나 `scripts/test-cdc.sql`을 실행합니다.

```bash
# 방법 A: 대화형 psql 접속 후 scripts/test-cdc.sql 내용 순서대로 실행
docker exec -it cdc-postgres-main psql -U postgres -d postgres

# 방법 B: 호스트 포트(5432)로 직접 접속
psql -h localhost -p 5432 -U postgres -d postgres
```

`INSERT INTO public.users (name, email) VALUES ('alice', 'alice@example.com');` 와 같이 CRUD SQL 쿼리가 실행되면 `docker logs -f cdc-echo` 에서 즉시 JSON 이벤트를 확인할 수 있습니다.

---

## 4. 실습으로 확인하는 핵심 개념 4가지

### ① 이벤트 JSON 구조와 `op` 코드

Echo 서버 로그의 `body`에 전달되는 JSON 페이로드 핵심 필드는 다음과 같습니다.

| `op` 값 | 의미                          | `before`                                        | `after`          |
| ------- | ----------------------------- | ----------------------------------------------- | ---------------- |
| `"r"`   | 초기 스냅샷 (Read)            | `null`                                          | 현재 행 데이터   |
| `"c"`   | 신규 삽입 (Create / `INSERT`) | `null`                                          | 삽입된 행 데이터 |
| `"u"`   | 수정 (Update / `UPDATE`)      | 변경 전 데이터 (`REPLICA IDENTITY`에 따라 다름) | 변경 후 데이터   |
| `"d"`   | 삭제 (Delete / `DELETE`)      | 삭제된 행 데이터                                | `null`           |

그 외 주요 필드:

- `source.lsn`: PostgreSQL WAL 상의 위치(Log Sequence Number)
- `source.ts_ms`: DB에서 실제 트랜잭션이 발생한 시각
- `ts_ms`: Debezium이 이벤트를 처리한 시각

### ② PostgreSQL `REPLICA IDENTITY` 차이

- **기본값(`DEFAULT`)**: `UPDATE` 시 WAL에 변경 후 값과 PK만 남기 때문에 Debezium 이벤트의 `before` 필드가 `null`로 들어옵니다.
- **`FULL` (`ALTER TABLE public.users REPLICA IDENTITY FULL;`)**: 변경 전 행의 **모든 컬럼**을 WAL에 기록하므로 `UPDATE` 시 `before` 객체에도 전체 이전 값이 담겨 옵니다. (단, WAL 크기가 증가합니다.)

### ③ Replication Slot과 장애 복구 (`offsets.dat` + `pg_replication_slots`)

PostgreSQL에서 아래 쿼리로 Debezium이 생성한 슬롯을 확인할 수 있습니다.

```sql
SELECT slot_name, plugin, active, restart_lsn, confirmed_flush_lsn
FROM pg_replication_slots;
```

**장애 복구 테스트:**

1. `docker stop cdc-debezium`으로 Debezium Server를 일시 중지합니다.
2. PostgreSQL에 `INSERT`를 몇 건 실행합니다.
3. `docker start cdc-debezium`으로 다시 켜면, `offsets.dat`의 마지막 LSN과 Replication Slot을 기준으로 **중단된 동안 쌓인 변경분까지 유실 없이 이어서 전송**됩니다.

> **운영 주의사항:** Debezium Server를 장기간 중단한 채 Replication Slot을 제거하지 않으면, PostgreSQL이 아직 소비되지 않은 WAL 세그먼트를 삭제하지 못해 디스크가 가득 찰 수 있습니다.

### ④ 초기화 (처음부터 다시 스냅샷 테스트하고 싶을 때)

DB 데이터와 `offsets.dat` 볼륨을 함께 삭제하고 재실행합니다.

```bash
docker compose down -v
docker compose up -d
```

---

## 5. 다음 단계: 다른 Sink로 확장하기

`conf/application.properties`에서 `debezium.sink.type`과 관련 속성만 바꾸면 동일한 구조로 다른 목적지에 연결할 수 있습니다.

- **Redis Streams (`debezium.sink.type=redis`)**: 가벼운 비동기 이벤트 큐가 필요할 때
- **RabbitMQ (`debezium.sink.type=rabbitmq`)**: 기존 메시지 브로커로 라우팅할 때
- **JDBC (`debezium.sink.type=jdbc`)**: 다른 RDB로 직접 변경 사항을 적재할 때
- **HTTP (`debezium.sink.type=http`)**: 사내 API 서버 Webhook 엔드포인트로 바로 푸시할 때
