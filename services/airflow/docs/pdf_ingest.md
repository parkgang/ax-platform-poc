# pdf_ingest DAG: PDF 임베딩 적재

SeaweedFS(S3)에 올라온 새 PDF를 **1분마다 확인**하고, 들어온 파일을 **Docling(OCR) → 청킹 → bge-m3 임베딩 → Qdrant** 순서로 적재합니다.

- 코드: [`dags/pdf_ingest.py`](../dags/pdf_ingest.py)
- 이미지: [`Dockerfile`](../Dockerfile) (Docling, EasyOCR, qdrant-client와 한국어 OCR 모델 포함)

---

## 1. 한눈에 보기

```text
          업로드                         pdf_ingest DAG (1분마다)
  사용자 ─────────> s3://docs/incoming/ ──> list_incoming ──> ingest_pdf × 파일 수
                                                               │  Docling(OCR) → 청킹 → 임베딩 → Qdrant
                                                               ├─ 성공 → s3://docs/processed/
                                                               └─ 실패(재시도 2회 후) → s3://docs/failed/
```

| 구성 요소 | 역할 |
| --- | --- |
| `incoming/` | 아직 처리하지 않은 파일. **폴더 위치가 곧 처리 상태**라서 별도의 이력 테이블이 없습니다. |
| `list_incoming` 태스크 | `incoming/`에 있는 PDF 목록을 반환합니다. 버킷이 없으면 만듭니다. |
| `ingest_pdf` 태스크 | 파일 1개를 처리합니다. 파일 수만큼 생성됩니다(dynamic task mapping). |
| Pool `pdf_ocr` | 동시에 실행되는 `ingest_pdf` 수를 제한합니다. 기본값은 1입니다. |
| Qdrant `pdf_documents` | 청크 벡터와 메타데이터(`doc_id`, `doc_type`, `owner_id` 등)를 저장합니다. |

---

## 2. 주기, 태스크, Pool의 관계 (헷갈리기 쉬운 부분)

세 가지가 각각 **다른 것**을 정합니다.

| 설정 | 정하는 것 | 값 | 흔한 오해 |
| --- | --- | --- | --- |
| `schedule` | `incoming/`을 **확인하는 간격** (새 파일을 몇 분 안에 집어 가는지) | 1분 | "1분에 1개씩 처리한다" ✗ |
| Pool `pdf_ocr` 슬롯 | 동시에 **처리하는** 태스크 수 (처리 속도) | 1 | 주기를 줄이면 빨라진다 ✗ |
| `max_active_runs` | 동시에 도는 DAG **실행** 수 | 1 (고정) | 이 값을 올리면 병렬 처리된다 ✗ (중복 처리 발생) |

### 2-1. 한 번 실행되면 밀린 파일을 "전부" 처리합니다

1분마다 하나씩 꺼내는 방식이 아닙니다. 실행이 시작된 시점에 `incoming/`에 있는 파일 **전체**를 태스크로 만듭니다.

```text
incoming/ 에 43개 → list_incoming → ingest_pdf 태스크 43개가 한꺼번에 생성됨
```

### 2-2. 태스크는 서로 독립이고, Pool 슬롯 수만큼만 동시에 실행됩니다

```text
Pool 슬롯 1개:
  실행 중:  [a.pdf] → 끝 → [b.pdf] → 끝 → [c.pdf] → ... → 43번째 끝 → DAG 실행 종료
  대기 줄:  b, c, d ... (슬롯이 비면 스케줄러가 다음 태스크를 넣음)
```

- **독립적인 프로세스입니다.** 태스크마다 프로세스가 따로 뜨고, 모델도 각자 로딩합니다(약 27초).
- **상태와 로그가 따로 남습니다.** UI에서 파일명별로 성공·실패·재시도 여부를 볼 수 있습니다(`map_index_template`으로 파일명을 표시).
- **실패해도 서로 영향이 없습니다.** b.pdf가 실패해도 c.pdf는 그대로 실행됩니다.
- **서로 기다리는 관계(의존성)가 아닙니다.** 차례대로 실행되는 건 슬롯이 1개뿐이기 때문입니다. 그래서 실행 순서는 보장되지 않습니다.

### 2-3. 처리하는 동안 1분 주기는 쌓이지 않고 건너뜁니다

`max_active_runs=1`이라서, 앞 실행이 끝나지 않으면 다음 주기는 시작되지 않습니다. 쌓아 두었다가 몰아서 실행하지도 않습니다(`catchup=False`). 앞 실행이 끝나면 다음 주기에서 그사이 들어온 파일을 처리합니다.

**실제 관찰 기록** (PDF 4개 업로드, Pool 슬롯 1):

```text
22:43:50  PDF 4개 업로드
22:44:00  [13:44 주기] 실행 시작 → ingest_pdf 4개 생성
22:44:07  running 1 · scheduled 3              ← 1개만 실행, 나머지는 대기
22:44:41  running 1 · scheduled 2 · success 1  ← 1개가 끝나면 다음 것이 실행
22:45:39  running 1 · scheduled 1 · success 2
22:46:02  running 1 · success 3
22:46:26  success 4 → 실행 종료                 ← 4개 약 2.5분 (파일당 약 35초)
          (13:45 주기는 앞 실행이 진행 중이라 건너뜀)
22:46:27  [13:46 주기] 실행 → incoming 비어 있음 → 1초 만에 종료
```

### 2-4. 왜 `max_active_runs`를 올리면 안 되나요?

DAG 실행이 2개 동시에 돌면, 둘 다 같은 시점의 `incoming/`을 보고 **같은 파일을 각자 태스크로 만들어 중복 처리**합니다. 처리량을 늘리고 싶으면 이 값이 아니라 **Pool 슬롯**을 올리세요. 태스크 하나는 파일 하나만 처리하기 때문에 슬롯을 늘려도 중복이 생기지 않습니다.

---

## 3. 처리 속도 조절 (Pool 슬롯)

### 측정값 (CPU 10코어, Docker 메모리 8GB)

| 항목 | 값 |
| --- | --- |
| 태스크 1개의 최대 메모리 | **약 1.5GB** |
| 모델 준비 (import + 초기화, 태스크마다 반복) | 약 27초 |
| PDF 변환 (1페이지, OCR 포함) | 3~19초 |
| 파일 1개 전체 | 약 30~45초 |

### 슬롯 수를 정하는 기준

```text
슬롯 수 ≈ (Docker 메모리 여유) ÷ 1.5GB
```

- 지금 환경은 다른 서비스(Trino, Neo4j, Debezium 등)가 약 6.4GB를 쓰고 있어서 여유가 약 1.3GB입니다. 그래서 **1이 최대**입니다.
- Docker Desktop 메모리를 늘리면 슬롯을 올릴 수 있습니다. 예를 들어 16GB라면 3~4 정도가 가능합니다.
- 예상 처리 시간: 46개 × 약 35초 ÷ 슬롯 수 → 슬롯 1이면 약 27분, 슬롯 3이면 약 9분입니다.

### 슬롯 수 바꾸기 (코드 수정·재배포 없음)

- **UI:** Admin → Pools → `pdf_ocr` → Slots 수정
- **CLI:** `docker exec ax-platform-airflow-worker-1 airflow pools set pdf_ocr 3 "pdf_ingest OCR 동시 처리 수"`

Pool은 `airflow-init` 컨테이너가 **없을 때만** 슬롯 1개로 만듭니다. 그래서 UI에서 바꾼 값은 재기동해도 유지됩니다. Pool을 지우면 `ingest_pdf`가 실행되지 않고 대기하니 지우지 마세요.

---

## 4. 실패와 재처리

| 상황 | 동작 |
| --- | --- |
| 일시적인 오류 (Ollama 지연 등) | 1분 간격으로 최대 2번 더 시도 |
| 3번 모두 실패 | `failed/`로 이동합니다. 다음 실행이 같은 파일을 붙잡고 반복 실패하지 않게 하기 위해서입니다. |
| 처리 도중 워커가 죽음 | 파일이 `incoming/`에 남아 다음 실행에서 다시 처리됩니다(Qdrant 저장이 성공한 뒤에만 이동하기 때문). |
| 텍스트가 하나도 추출되지 않은 PDF | 실패로 처리합니다. 재시도 후 `failed/`로 이동합니다. |
| 같은 파일을 다시 처리하고 싶을 때 | `incoming/`에 다시 업로드합니다. 기존 청크를 지우고 새로 저장해서 중복이 생기지 않습니다. |

`failed/`에 있는 파일은 원인을 확인한 뒤 `incoming/`으로 옮기면 다시 처리됩니다.

```bash
aws --endpoint-url http://localhost:8333 s3 mv s3://docs/failed/a.pdf s3://docs/incoming/a.pdf
```

---

## 5. 저장 형식 (Qdrant `pdf_documents`)

| payload 필드 | 설명 | 인덱스 |
| --- | --- | --- |
| `source` | 파일명 | ✓ |
| `doc_id`, `doc_type`, `owner_type`, `owner_id` | `documents` 테이블(원본 DB)의 메타데이터 | ✓ |
| `title`, `issued_at` | 문서 제목, 발행일 | |
| `chunk_index`, `page_numbers` | 청크 순서, 원본 페이지 | |
| `text` | 청크 본문 (소속 제목 포함) | |
| `sha256` | 원본 파일 해시 | |

- 벡터는 bge-m3(1024차원), 거리 측정은 Cosine입니다.
- 포인트 ID는 `uuid5("파일명:청크번호")`입니다. 같은 파일을 다시 처리하면 덮어씁니다.
- `documents` 테이블에 없는 파일이어도 적재는 됩니다. 메타데이터 필드만 비어 있습니다.

---

## 6. 실행 방법

```bash
# 0. 임베딩 모델 (호스트 Ollama)
ollama pull bge-m3

# 1. 이미지 빌드 + 기동 (저장소 루트에서)
docker compose up -d --build --wait

# 2. PDF 업로드 (docs 버킷은 DAG 첫 실행 때 자동 생성됨. 먼저 올리려면 s3 mb s3://docs)
export AWS_ACCESS_KEY_ID=admin AWS_SECRET_ACCESS_KEY=password AWS_DEFAULT_REGION=us-east-1
aws --endpoint-url http://localhost:8333 s3 cp services/qdrant/data/pdf/ s3://docs/incoming/ --recursive

# 3. UI(http://localhost:8080)에서 pdf_ingest 를 활성화하면 1분 안에 처리가 시작됩니다
```

**진행 상황 확인**

```bash
aws --endpoint-url http://localhost:8333 s3 ls s3://docs/ --recursive  # 폴더별 파일
curl -s localhost:6333/collections/pdf_documents | jq .result.points_count  # 저장된 청크 수
```

접속 정보는 `docker-compose.yaml`의 `AIRFLOW_CONN_SEAWEEDFS_S3`, `AIRFLOW_CONN_UNIVERSITY_DB`, `PDF_INGEST_*` 환경변수에 있습니다.
