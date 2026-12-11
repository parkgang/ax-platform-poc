# ax-platform-poc

AX 플랫폼 컨셉 프로젝트입니다. 가상의 ○○대학교 데이터를 가지고 **정형/비정형 데이터 수집 → 가공 → 저장 → AI 질의응답**까지 한 번에 돌려 봅니다.

![AX 플랫폼 설계도](assets/ax-platform-poc.png)

설계도 원본: [assets/ax-platform-poc.excalidraw](assets/ax-platform-poc.excalidraw) (<https://excalidraw.com> 에서 열어 수정)

- 정형 데이터: 원본 Postgres → Debezium CDC → Iceberg(데이터 레이크) → Airflow(개인정보 마스킹) → consumer Postgres
- 비정형 데이터: PDF 46개 → SeaweedFS → Airflow + Worker(Docling OCR, BGE-M3 임베딩) → Qdrant / Iceberg
- 관계 데이터: Neo4j 온톨로지 (학생·교수·과목·기숙사·문서·연구분야)
- AI: LangGraph 에이전트가 온톨로지 → RDB → PDF 를 오가며 조회하고 답합니다 (Next.js 채팅 UI)

```text
 cdc-postgres-main ──Debezium──> Iceberg(cdc.*) ──Airflow(마스킹)──> postgres-consumer(public.*) ─┐
                                                                                              │
 PDF ──> SeaweedFS(s3://pdf) ──Airflow(등록)──> pdf-embedding-worker ──> Qdrant(documents)  ───┤
                                                        └─────────────> Iceberg(pdf.*)      ───┤
                                                                                              ▼
 Neo4j 온톨로지 ─────────────────────────────────────────────────────────────> LangGraph 에이전트 ──> 채팅 UI
                                                                           (apps/chat/backend)    (apps/chat)
                                          호스트 Ollama: bge-m3(임베딩), qwen2.5:3b(답변)
```

## 1. 설치할 것

| 도구 | 버전 | 용도 | 설치 (macOS) |
| --- | --- | --- | --- |
| Docker Desktop | Compose **v2.20 이상** (`include` 사용) | 데이터 플랫폼 컨테이너 전체 | <https://www.docker.com/products/docker-desktop/> |
| make | 아무 버전 | 실행 단축 명령 | macOS 기본 포함 (`xcode-select --install`) |
| Ollama | 최신 | 임베딩·LLM 을 호스트에서 실행 | `brew install ollama` |
| Node.js | **26.14.0 이상** (`apps/chat/.nvmrc`) | 채팅 UI + LangGraph 에이전트 | `nvm install` (apps/chat 에서) |

Ollama 모델:

```bash
ollama pull bge-m3        # 임베딩 (PDF 파이프라인과 에이전트 질의가 같은 모델을 써야 함)
ollama pull qwen2.5:3b    # 답변 합성 · 일반 대화
```

선택:

- `psql`, `jq`, AWS CLI — 결과 확인할 때 편합니다. 없어도 `docker exec` 로 다 확인할 수 있습니다.
- DataGrip / DBeaver — Trino(`jdbc:trino://localhost:8081/iceberg`), Postgres 조회용.

**리소스:** 컨테이너가 20개 가까이 뜹니다 (Airflow 7개, Trino, Neo4j, Docling Worker 등). Docker Desktop 메모리를 **8GB 이상**으로 잡으세요. 메모리가 모자라면 Trino 가 OOM 으로 죽거나 Neo4j healthcheck 가 밀립니다 ([알려진 문제](apps/chat/backend/README.md#6-데이터-현황--주의점-2026-12-09-확인)).

## 2. 실행

### 2-1. Ollama 기동

```bash
ollama serve    # 이미 앱으로 떠 있으면 생략
```

### 2-2. 데이터 플랫폼 기동

```bash
make up         # 전체 기동 (초기화 작업 포함, healthy 될 때까지 대기)
```

처음에는 `pdf-embedding-worker` 이미지를 빌드합니다. Worker 는 Docling/torch 와 OCR 모델을 받아서 **수 분** 걸립니다.

기동하면 자동으로 일어나는 일:

| 순서 | 내용 |
| --- | --- |
| `seaweedfs` → `seaweedfs-init` → `iceberg-rest` → `debezium-server` | warehouse 버킷 생성, 원본 DB 를 Iceberg `cdc.*` 로 스냅샷 후 실시간 복제 |
| `neo4j` (기동 후 `post_start` 훅) | 대학교 온톨로지 시드 적재 (노드 175개, 관계 399개) |
| `airflow-postgres`/`airflow-redis` → `airflow-init` → Airflow 컴포넌트 | Airflow 3 (CeleryExecutor) |
| `postgres_consumer`/`seaweedfs`/`iceberg-rest` → `pdf-embedding-init` → `pdf-embedding-worker` | `pdf.*` 스키마·버킷·Iceberg 테이블 생성, 시드 PDF 46개 업로드 |

### 2-3. 데이터 적재 기다리기

아래 두 DAG 는 켜진 상태로 등록되어(`is_paused_upon_creation=False`) 기동 후 자동으로 돕니다. 진행 상황은 <http://localhost:8080> (airflow / airflow) 에서 봅니다. 바로 돌리려면 `Trigger` 를 누르세요.

| DAG | 주기 | 하는 일 |
| --- | --- | --- |
| `cdc_iceberg_to_consumer` | 5분 | Iceberg `cdc.*` → 주민번호·전화번호 마스킹 → consumer `public.*` |
| `pdf_embedding_pipeline` | 2분 | 버킷의 PDF 를 작업 큐에 등록 (처리는 Worker) |

PDF 46개를 OCR·임베딩하는 데 Worker 1개 기준 수십 분 걸릴 수 있습니다. 다 들어왔는지 확인합니다.

```bash
# consumer 업무 테이블 (CDC 복제, 마스킹됨)
docker exec postgres-consumer psql -U admin -d consumer -c "select student_id, name, phone from students limit 3"
# PDF 처리 상태 (46개 모두 SUCCESS 가 목표)
docker exec postgres-consumer psql -U admin -d consumer -c "select status, count(*) from pdf.documents group by 1"
```

### 2-4. 채팅 UI + LangGraph 에이전트

```bash
cd apps/chat
nvm use                      # Node 26.14
npm install
cp .env.example .env         # 기본값이 로컬 compose 기준이라 보통 수정할 필요 없음

# 터미널 1: LangGraph 에이전트 (http://localhost:2024)
npx @langchain/langgraph-cli dev --no-browser
# 터미널 2: 채팅 UI (http://localhost:3000)
npm run dev
```

<http://localhost:3000> 에서 질문해 보세요. 데모 데이터 기준일은 2026-12-08 입니다 (`.env` 의 `AS_OF_DATE`).

- 이서연 학생 2학기 기숙사 납부 내역에 이상한 점 있어?
- 박지우 학생 장학금이 등록금에 제대로 반영됐어?
- 홍길동 학생의 교수님 근속 기간은? (동명이인 → 되묻기)
- 휴학은 최대 몇 년까지 할 수 있어?

질문 12개의 탐색 경로와 기대 답은 [apps/chat/backend/README.md](apps/chat/backend/README.md) 에 있습니다.

### 2-5. 자주 쓰는 명령

```bash
make help               # 명령 목록
make ps                 # 상태 확인
make logs s=debezium-server
make up s="qdrant"      # 특정 서비스만 기동
make build s=pdf-embedding-worker
make down               # 중지 (데이터 유지)
make reset              # 볼륨·Qdrant 데이터까지 삭제 후 처음부터 다시 기동
```

## 3. 접속 정보

| 서비스 | 주소 | 계정 |
| --- | --- | --- |
| 채팅 UI | http://localhost:3000 | |
| LangGraph 에이전트 | http://localhost:2024 ([Studio](https://smith.langchain.com/studio?baseUrl=http://localhost:2024)) | |
| Airflow | http://localhost:8080 | airflow / airflow |
| Trino (Iceberg 조회) | http://localhost:8081 | 사용자 이름 아무거나, 비밀번호 없음 |
| Iceberg REST 카탈로그 | http://localhost:8181 | |
| SeaweedFS S3 | http://localhost:8333 | admin / password |
| SeaweedFS Master / Volume / Filer | http://localhost:9333 / 8082 / 8888 | |
| Neo4j Browser | http://localhost:7474 (bolt 7687) | neo4j / password123 |
| Qdrant Dashboard | http://localhost:6333/dashboard | |
| Postgres 원본 (CDC 소스) | localhost:5432 / `postgres` | postgres / postgres |
| Postgres consumer | localhost:5433 / `consumer` | admin / password123 |
| Ollama (호스트) | http://localhost:11434 | |

모든 계정·비밀번호는 로컬 데모용입니다.

## 4. 디렉터리와 문서

| 경로 | 역할 | 문서 |
| --- | --- | --- |
| `compose.yaml`, `Makefile` | 전체 실행 진입점 (`services/*` compose 를 `include`) | 이 문서 |
| `assets` | 설계도 (`.png`, Excalidraw 원본) | 이 문서 상단 |
| `services/debezium` | 원본 Postgres(대학 시드) + Debezium Server → Iceberg CDC | [README](services/debezium/README.md) |
| `services/iceberg` | SeaweedFS + Iceberg REST 카탈로그 + Trino | [README](services/iceberg/README.md) |
| `services/postgres` | consumer Postgres (마스킹된 업무 데이터 + PDF 작업 큐) | [README](services/postgres/README.md) |
| `services/airflow` | CDC 동기화·마스킹 DAG, PDF 파이프라인 DAG | [README](services/airflow/README.md) |
| `services/pdf-embedding` | PDF 파싱·청킹·임베딩 Worker | [README](services/pdf-embedding/README.md) |
| `services/qdrant` | Qdrant 컨테이너 + 시드 PDF 46개 | [README](services/qdrant/README.md) |
| `services/ontology` | Neo4j 온톨로지 + 시드 적재 | [README](services/ontology/README.md) |
| `apps/chat` | Next.js 채팅 UI (assistant-ui) | [README](apps/chat/README.md) |
| `apps/chat/backend` | LangGraph 에이전트 (라우팅·탐색 계획·답변 검증) | [README](apps/chat/backend/README.md) |
| `prototypes` | 합치기 전 구성 요소별 컨셉 검증 코드 (본 프로젝트와 독립, 참고용) | [README](prototypes/README.md) |

## 5. 문제 해결

| 증상 | 확인 |
| --- | --- |
| `make up` 이 `include` 를 모른다고 실패 | `docker compose version` 이 v2.20 이상인지 |
| PDF 가 `PENDING` 에서 안 넘어감 | 호스트 Ollama 에 `bge-m3` 가 있는지 (`ollama list`), `make logs s=pdf-embedding-worker`. DAG `report_status` 로그에 Worker 경고가 있는지 |
| PDF 가 `pdf.documents` 에 등록조차 안 됨 | Airflow 에서 `pdf_embedding_pipeline` 이 일시정지되지 않았는지 |
| consumer 에 `students` 테이블이 없음 | `cdc_iceberg_to_consumer` 실행 기록, `iceberg-trino` 가 떠 있는지 |
| 채팅 답이 `조회에 실패했습니다: ECONNREFUSED` | 해당 컨테이너가 떠 있는지 (`make ps`). `/lake` 만 실패하면 Trino OOM → `docker start iceberg-trino` |
| 채팅 답이 매우 느림 (1분 이상) | `CHAT_MODEL`/`SYNTH_MODEL` 이 `qwen3:4b` 같은 추론 모델이 아닌지 (기본 `qwen2.5:3b`) |
| 포트 충돌 | 5432(원본 Postgres), 8080(Airflow) 등을 쓰는 로컬 프로세스 종료 |
