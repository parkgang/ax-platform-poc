"""
CDC 동기화 DAG (Iceberg → PII 마스킹 → PostgreSQL consumer)

Debezium이 원본 DB(cdc-postgres-main)의 변경분을 Iceberg(iceberg.cdc.cdc_public_*)에 쌓아 두면,
이 DAG가 주기적으로 그 테이블들을 읽어 개인정보를 가린 뒤 consumer DB(postgres-consumer)에 반영한다.

    cdc-postgres-main ──Debezium──> Iceberg ──[이 DAG]──> postgres-consumer
                                    (원본 그대로)   extract → mask → load   (마스킹된 사본)

[Iceberg 테이블의 모양 (Debezium Iceberg sink 설정: upsert=true, upsert-keep-deletes=true)]

    - 원본 PK(= Iceberg identifier field) 하나당 행이 1개 남는다 (최신 상태로 덮어씀).
    - 원본에서 지운 행도 사라지지 않고 "삭제 표시"가 붙은 채로 남는다.
    - Debezium이 붙이는 메타 컬럼 (원본에는 없음 → consumer 에는 옮기지 않는다)
        __op            c(insert) / u(update) / d(delete) / r(초기 스냅샷)
        __deleted       'true' 이면 원본에서 삭제된 행
        __source_ts_ns  원본 DB에서 변경이 일어난 시각 (ns)
        __table, __db   원본 테이블/DB 이름

[실행 흐름]  테이블 1개 = 매핑 태스크 1개 (dynamic task mapping, UI에서 테이블 이름으로 보임)

    list_tables ──> extract[t] ──> mask_pii[t] ──> load[t]

    1. list_tables : Iceberg 의 cdc_public_* 테이블 목록 + 컬럼 타입 + PK 를 모은다.
    2. extract     : Trino 로 읽어서 PK 마다 최신 행 1개만 남기고, 살아 있는 행 / 삭제된 행으로 나눈다.
    3. mask_pii    : pii_masking.mask_rows() 로 주민번호(resident_no)·연락처(phone)를 가린다.
                     이름(name)은 가리지 않는다 (챗봇이 이름으로 사람을 찾아야 함).
                     → "원본이 consumer 로 그대로 넘어가지 않는다"는 걸 DAG 그래프에서 보이게
                       일부러 별도 태스크로 둔다.
    4. load        : consumer 에 테이블이 없으면 만들고, 컬럼이 늘었으면 따라 추가한 뒤
                     PK 기준 upsert + 삭제된 행 DELETE.
                     PK 가 없는 테이블은 upsert 할 기준이 없으므로 전체 교체(TRUNCATE 후 INSERT).

[매번 전체를 읽는 이유]
    - 데모 데이터가 테이블당 수십~수백 행이라 증분(워터마크) 관리보다 전체 읽기가 단순하고 안전하다.
    - 같은 실행을 몇 번 반복해도 결과가 같다 (upsert + 이미 마스킹된 값은 다시 가리지 않음).
    - 데이터가 커지면 __source_ts_ns 를 워터마크로 써서 증분으로 바꾸면 된다.

[접속 정보]
    - Trino / Iceberg REST : 같은 docker 네트워크의 컨테이너 이름으로 접속 (환경변수로 덮어쓰기 가능)
    - consumer DB          : AIRFLOW_CONN_CONSUMER_DB 환경변수(pdf_ingest 의 AIRFLOW_CONN_* 와 같은 방식)가
                             있으면 그걸 쓰고, 없으면 postgres/docker-compose.yml 의 기본값으로 접속한다.
"""

import os
import sys
from datetime import timedelta
from pathlib import Path

import pendulum
import requests
from airflow.sdk import dag, get_current_context, task

# dags/ 폴더의 pii_masking.py 를 import 하기 위해 (Airflow 가 보통 dags/ 를 sys.path 에 넣지만 확실히 해 둔다)
sys.path.insert(0, str(Path(__file__).parent))
from pii_masking import mask_rows, masked_columns  # noqa: E402

# ---------------------------------------------------------------------------
# 설정값 (환경변수로 덮어쓸 수 있음)
# ---------------------------------------------------------------------------

# Trino: Iceberg 테이블을 SQL 로 읽는다. 이미지에 trino 파이썬 클라이언트가 없어서 REST API 를 직접 호출한다.
TRINO_URL = os.getenv("CDC_SYNC_TRINO_URL", "http://iceberg-trino:8080")
TRINO_USER = os.getenv("CDC_SYNC_TRINO_USER", "airflow")
ICEBERG_CATALOG = "iceberg"
ICEBERG_SCHEMA = os.getenv("CDC_SYNC_ICEBERG_SCHEMA", "cdc")

# Iceberg REST 카탈로그: 테이블의 PK(identifier field)는 Trino 로는 안 보여서 카탈로그에서 직접 읽는다.
ICEBERG_REST_URL = os.getenv(
    "CDC_SYNC_ICEBERG_REST_URL", "http://iceberg-rest:8181"
)

# Debezium 테이블 이름 규칙: <topic.prefix>_<schema>_<table>  →  consumer 에는 <table> 이름으로 만든다
TABLE_PREFIX = "cdc_public_"

# consumer DB 접속 URI
CONSUMER_DB_URI = os.getenv(
    "AIRFLOW_CONN_CONSUMER_DB",
    "postgresql://admin:password123@postgres-consumer:5432/consumer",
)
CONSUMER_SCHEMA = os.getenv("CDC_SYNC_CONSUMER_SCHEMA", "public")

# Debezium 이 붙인 메타 컬럼은 모두 "__" 로 시작한다 → consumer 에는 옮기지 않는다
META_PREFIX = "__"


# ---------------------------------------------------------------------------
# 헬퍼 함수 (태스크 안에서만 호출)
# ---------------------------------------------------------------------------


def _trino_query(sql: str) -> tuple[list[str], list[list]]:
    """Trino REST API 로 쿼리를 실행하고 (컬럼 이름 목록, 행 목록)을 반환한다.

    Trino 는 결과를 한 번에 주지 않고 nextUri 를 따라가며 조금씩 받아야 한다.
    값은 JSON 으로 오므로 date/timestamp 는 문자열이다 → PostgreSQL 이 컬럼 타입에 맞춰 해석한다.
    """
    headers = {"X-Trino-User": TRINO_USER}
    response = requests.post(
        f"{TRINO_URL}/v1/statement", data=sql, headers=headers, timeout=60
    )
    response.raise_for_status()
    payload = response.json()

    columns: list[str] = []
    rows: list[list] = []
    while True:
        if "error" in payload:
            raise RuntimeError(
                f"Trino 쿼리 실패: {payload['error'].get('message')}\nSQL: {sql}"
            )
        if not columns and "columns" in payload:
            columns = [c["name"] for c in payload["columns"]]
        rows.extend(payload.get("data", []))

        next_uri = payload.get("nextUri")
        if not next_uri:
            break
        response = requests.get(next_uri, headers=headers, timeout=60)
        response.raise_for_status()
        payload = response.json()

    return columns, rows


def _iceberg_primary_key(iceberg_table: str) -> list[str]:
    """Iceberg 카탈로그에서 테이블의 identifier field(= 원본 PK) 이름 목록을 읽는다.

    Debezium 은 원본 PK 를 Iceberg identifier field 로 등록한다. PK 가 없는 원본 테이블이면 빈 목록.
    """
    response = requests.get(
        f"{ICEBERG_REST_URL}/v1/namespaces/{ICEBERG_SCHEMA}/tables/{iceberg_table}",
        timeout=30,
    )
    response.raise_for_status()
    metadata = response.json()["metadata"]

    schema = next(
        s
        for s in metadata["schemas"]
        if s["schema-id"] == metadata["current-schema-id"]
    )
    names_by_id = {f["id"]: f["name"] for f in schema["fields"]}
    return [names_by_id[i] for i in schema.get("identifier-field-ids", [])]


def _pg_type(trino_type: str) -> str:
    """Trino(Iceberg) 컬럼 타입 → PostgreSQL 컬럼 타입. 모르는 타입은 text 로 둔다."""
    t = trino_type.lower()
    if t.startswith("varchar") or t.startswith("char"):
        return "text"
    if t.startswith("decimal"):
        return t.replace("decimal", "numeric")
    if t.startswith("timestamp"):
        return "timestamptz" if "with time zone" in t else "timestamp"
    if t.startswith("time"):
        return "time"
    return {
        "integer": "integer",
        "bigint": "bigint",
        "smallint": "smallint",
        "tinyint": "smallint",
        "double": "double precision",
        "real": "real",
        "boolean": "boolean",
        "date": "date",
        "uuid": "uuid",
        "varbinary": "bytea",
    }.get(t, "text")


def _q(identifier: str) -> str:
    """SQL 식별자(테이블/컬럼 이름)를 큰따옴표로 감싼다."""
    return '"' + identifier.replace('"', '""') + '"'


def _ensure_table(cur, table: str, columns: list[dict], pk: list[str]) -> None:
    """consumer 에 테이블이 없으면 만들고, 있으면 새로 생긴 컬럼만 추가한다.

    - 컬럼 삭제/타입 변경은 따라가지 않는다 (데이터 손실 위험 → 사람이 판단).
    - Debezium(allow-field-addition=true)이 원본의 컬럼 추가를 Iceberg 에 반영하면
      다음 실행에서 consumer 에도 같은 컬럼이 생긴다.
    """
    full_name = f"{_q(CONSUMER_SCHEMA)}.{_q(table)}"
    column_sql = [f"{_q(c['name'])} {c['pg_type']}" for c in columns]
    if pk:
        column_sql.append(f"PRIMARY KEY ({', '.join(_q(k) for k in pk)})")
    cur.execute(
        f"CREATE TABLE IF NOT EXISTS {full_name} ({', '.join(column_sql)})"
    )

    cur.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = %s AND table_name = %s",
        (CONSUMER_SCHEMA, table),
    )
    existing = {r[0] for r in cur.fetchall()}
    for c in columns:
        if c["name"] not in existing:
            print(f"컬럼 추가: {table}.{c['name']} ({c['pg_type']})")
            cur.execute(
                f"ALTER TABLE {full_name} ADD COLUMN {_q(c['name'])} {c['pg_type']}"
            )


# ---------------------------------------------------------------------------
# DAG 정의
# ---------------------------------------------------------------------------


@dag(
    dag_id="cdc_iceberg_to_consumer",
    # 5분마다 실행. UI의 ▶(Trigger) 버튼으로 언제든 수동 실행도 가능하다.
    schedule="*/5 * * * *",
    start_date=pendulum.datetime(2026, 12, 8, tz="Asia/Seoul"),
    # 매번 전체를 읽어서 맞추므로 지난 구간을 몰아서 실행할 필요가 없다
    catchup=False,
    # 두 실행이 같은 테이블에 동시에 쓰지 않도록 한 번에 하나씩만
    max_active_runs=1,
    default_args={"retries": 1, "retry_delay": timedelta(minutes=1)},
    # 기본 활성화
    is_paused_upon_creation=False,
    tags=["cdc", "iceberg", "pii", "consumer"],
)
def cdc_iceberg_to_consumer():

    @task
    def list_tables() -> list[dict]:
        """동기화할 Iceberg 테이블 목록과 각 테이블의 컬럼·PK 정보를 모은다."""
        _, rows = _trino_query(f"""
            SELECT table_name, column_name, data_type
            FROM {ICEBERG_CATALOG}.information_schema.columns
            WHERE table_schema = '{ICEBERG_SCHEMA}'
              AND table_name LIKE '{TABLE_PREFIX}%'
            ORDER BY table_name, ordinal_position
            """)

        tables: dict[str, dict] = {}
        for iceberg_table, column, data_type in rows:
            info = tables.setdefault(
                iceberg_table,
                {
                    "iceberg_table": iceberg_table,
                    "table": iceberg_table.removeprefix(TABLE_PREFIX),
                    "columns": [],
                    "meta_columns": [],
                },
            )
            if column.startswith(META_PREFIX):
                info["meta_columns"].append(column)
            else:
                info["columns"].append(
                    {"name": column, "pg_type": _pg_type(data_type)}
                )

        for info in tables.values():
            info["pk"] = _iceberg_primary_key(info["iceberg_table"])

        result = sorted(tables.values(), key=lambda t: t["table"])
        for t in result:
            print(
                f"{t['table']}: 컬럼 {len(t['columns'])}개, PK={t['pk'] or '(없음 → 전체 교체)'}"
            )
        return result

    @task(
        map_index_template="{{ cdc_table }}",
        # Trino 는 로컬 docker(메모리 여유 작음)에서 돈다. 13개 테이블을 한꺼번에 쿼리하면
        # Trino 컨테이너가 OOM 으로 죽은 적이 있어서 동시에 2개씩만 읽는다.
        max_active_tis_per_dag=2,
    )
    def extract(table_info: dict) -> dict:
        """Iceberg 에서 테이블을 읽어 PK 마다 최신 행 1개만 남기고, 살아 있는 행 / 삭제된 행으로 나눈다."""
        get_current_context()["cdc_table"] = table_info["table"]  # UI 표시용

        names = [c["name"] for c in table_info["columns"]]
        pk = table_info["pk"]
        meta = set(table_info["meta_columns"])
        select_cols = ", ".join(_q(n) for n in names)
        source = f"{ICEBERG_CATALOG}.{ICEBERG_SCHEMA}.{_q(table_info['iceberg_table'])}"

        # 삭제 표시: __deleted = 'true' 또는 __op = 'd'
        deleted_expr = (
            " OR ".join(
                expr
                for col, expr in [
                    ("__deleted", "coalesce(__deleted, 'false') = 'true'"),
                    ("__op", "coalesce(__op, '') = 'd'"),
                ]
                if col in meta
            )
            or "false"
        )

        if pk:
            # upsert 모드라 보통 PK 당 1행이지만, 혹시 여러 버전이 있어도 가장 최근 변경만 쓴다
            order_by = (
                "__source_ts_ns DESC NULLS LAST"
                if "__source_ts_ns" in meta
                else "1"
            )
            sql = f"""
                SELECT {select_cols}, is_deleted FROM (
                    SELECT {select_cols},
                           ({deleted_expr}) AS is_deleted,
                           row_number() OVER (
                               PARTITION BY {', '.join(_q(k) for k in pk)} ORDER BY {order_by}
                           ) AS rn
                    FROM {source}
                ) WHERE rn = 1
            """
        else:
            # PK 가 없으면 "같은 행"을 구분할 수 없으므로 삭제 표시가 없는 행 전체를 현재 상태로 본다
            sql = f"SELECT {select_cols}, ({deleted_expr}) AS is_deleted FROM {source}"

        _, rows = _trino_query(sql)

        live, deleted_keys = [], []
        for row in rows:
            record = dict(zip(names, row[:-1]))
            if row[-1]:
                if pk:
                    deleted_keys.append([record[k] for k in pk])
            else:
                live.append(record)

        print(
            f"{table_info['table']}: 살아 있는 행 {len(live)}개, 삭제된 행 {len(deleted_keys)}개"
        )
        return {**table_info, "rows": live, "deleted_keys": deleted_keys}

    @task(map_index_template="{{ cdc_table }}")
    def mask_pii(data: dict) -> dict:
        """[데이터 처리 단계] 개인정보 마스킹: 주민번호(resident_no)·연락처(phone).

        규칙은 pii_masking.py 한 곳에서 관리한다 (컬럼 이름 기준 → 어느 테이블이든 같은 규칙).
        이름(name)은 가리지 않는다.
        """
        table = data["table"]
        get_current_context()["cdc_table"] = table  # UI 표시용

        targets = masked_columns(table, [c["name"] for c in data["columns"]])
        if not targets:
            print(f"{table}: 마스킹 대상 컬럼 없음")
            return data

        masked = mask_rows(table, data["rows"])
        print(f"{table}: {targets} 컬럼 마스킹 ({len(masked)}행)")
        if masked:
            # 로그로 결과를 눈으로 확인할 수 있게 한 행만 보여준다 (원본 값은 찍지 않는다)
            print(f"예시: { {c: masked[0][c] for c in targets} }")
        return {**data, "rows": masked}

    @task(map_index_template="{{ cdc_table }}")
    def load(data: dict) -> None:
        """consumer 에 테이블을 맞추고(생성/컬럼 추가) 행을 반영한다. 한 트랜잭션으로 처리한다."""
        import psycopg

        table = data["table"]
        get_current_context()["cdc_table"] = table  # UI 표시용

        names = [c["name"] for c in data["columns"]]
        pk = data["pk"]
        full_name = f"{_q(CONSUMER_SCHEMA)}.{_q(table)}"
        col_list = ", ".join(_q(n) for n in names)
        placeholders = ", ".join(["%s"] * len(names))
        values = [[row[n] for n in names] for row in data["rows"]]

        # with 블록을 정상 종료하면 commit, 예외가 나면 rollback → 반쯤 반영된 상태가 남지 않는다
        with psycopg.connect(CONSUMER_DB_URI) as conn, conn.cursor() as cur:
            _ensure_table(cur, table, data["columns"], pk)

            if pk:
                # PK 기준 upsert: 있으면 PK 외 컬럼을 덮어쓰고, 없으면 새로 넣는다
                non_pk = [n for n in names if n not in pk]
                on_conflict = (
                    "DO UPDATE SET "
                    + ", ".join(f"{_q(n)} = EXCLUDED.{_q(n)}" for n in non_pk)
                    if non_pk
                    else "DO NOTHING"
                )
                if values:
                    cur.executemany(
                        f"INSERT INTO {full_name} ({col_list}) VALUES ({placeholders}) "
                        f"ON CONFLICT ({', '.join(_q(k) for k in pk)}) {on_conflict}",
                        values,
                    )
                # 원본에서 지워진 행은 consumer 에서도 지운다
                if data["deleted_keys"]:
                    where = " AND ".join(f"{_q(k)} = %s" for k in pk)
                    cur.executemany(
                        f"DELETE FROM {full_name} WHERE {where}",
                        data["deleted_keys"],
                    )
                print(
                    f"{table}: upsert {len(values)}행, 삭제 {len(data['deleted_keys'])}행"
                )
            else:
                # PK 가 없으면 upsert 기준이 없으므로 전체 교체
                cur.execute(f"TRUNCATE {full_name}")
                if values:
                    cur.executemany(
                        f"INSERT INTO {full_name} ({col_list}) VALUES ({placeholders})",
                        values,
                    )
                print(f"{table}: PK 없음 → 전체 교체 {len(values)}행")

    # 테이블마다 extract → mask_pii → load 가 한 줄로 이어진다
    tables = list_tables()
    load.expand(data=mask_pii.expand(data=extract.expand(table_info=tables)))


cdc_iceberg_to_consumer()
