# LangGraph Backend (`agent.ts`)

사용자 질문을 router 가 분류해서 온톨로지(Neo4j) · RDB(postgres_consumer) · PDF(Qdrant) · 데이터 레이크(Iceberg) 중 알맞은 저장소를 조회한다.
기대하는 질의 흐름은 `대학교 AX 데모 데이터.zip` 의 `index.html`(예시 질문 12개)을 기준으로 한다.

- 1단계(완료): 저장소별 연결 + router 에서 각 저장소 호출 확인
- 2단계(설계안, 미구현): 질문 조건별 라우팅 → [4. Router 설계안](#4-router-설계안-2단계-미구현)

## 1. 구조

```text
backend/
├── agent.ts               # StateGraph: router → graph | rdb | vector | lake | chat
└── datasources/
    ├── config.ts          # 접속 정보 (환경변수, 기본값은 로컬 compose 기준)
    ├── rdb.ts             # postgres_consumer   (pg)
    ├── graph.ts           # Neo4j               (neo4j-driver)
    ├── vector.ts          # Qdrant + bge-m3     (@qdrant/js-client-rest, Ollama /api/embed) — documents + pdf_documents
    └── lake.ts            # Iceberg via Trino   (trino-client)
```

```text
START → router ─┬─ graph  (온톨로지: 엔티티의 1-hop 관계)
                ├─ rdb    (학생·교수·과목 기본 정보)
                ├─ vector (PDF 의미 검색 top-5, Qdrant 두 컬렉션)
                ├─ lake   (CDC 변경 이력 / PDF 청크 보관 현황)
                └─ chat   (일반 대화, qwen3:4b)
        → END
```

데이터 노드는 현재 LLM 없이 조회 결과를 그대로 반환한다 (연결 검증용, 응답 첫 줄에 `[route: …]` 표시). 일반 대화(chat)만 LLM 을 쓴다.

## 2. 저장소 연결 방식

MCP 서버 대신 **각 제품의 공식 클라이언트 라이브러리**를 LangGraph 프로세스 안에서 직접 호출한다.

| 저장소 | 접속 | 사용 라이브러리 | MCP 를 쓰지 않은 이유 |
| --- | --- | --- | --- |
| Neo4j (온톨로지) | `bolt://localhost:7687` | `neo4j-driver` (Neo4j 공식) | 공식 MCP(`neo4j/mcp`, Go)가 있으나 LLM 이 Cypher 를 직접 작성하는 방식이라 4B 모델로는 불안정. 실행 프로세스도 하나 늘어남 |
| Qdrant (벡터) | `http://localhost:6333`, 컬렉션 `documents` + `pdf_documents` | `@qdrant/js-client-rest` (공식) | 공식 MCP(`mcp-server-qdrant`)는 FastEmbed 임베딩만 지원 → 이미 적재된 bge-m3 named vector(`dense`)를 검색할 수 없음 |
| Postgres (consumer) | `localhost:5433/consumer` | `pg` (node-postgres, 사실상 표준) | 공식 reference MCP(`@modelcontextprotocol/server-postgres`)는 아카이브됨, 공식 후속 없음 |
| Iceberg | Trino `http://localhost:8081`, 카탈로그 `iceberg` | `trino-client` (trinodb 공식) | Trino 공식 MCP 없음 |

- 질의 임베딩은 파이프라인(`services/pdf-embedding/app/services/embedding_service.py`)과 같은 Ollama `/api/embed` + `bge-m3` 를 써야 벡터 공간이 맞는다.
### Qdrant 컬렉션 2개를 함께 사용

| 컬렉션 | 적재 주체 | 문서 수 | 벡터 | 본문 필드 | 업무 메타데이터 |
| --- | --- | --- | --- | --- | --- |
| `documents` | `pdf-embedding-worker` 파이프라인 | 46개 (전체) | named `dense` | `content` (표는 Markdown) | 없음 |
| `pdf_documents` | `services/qdrant` 실습 | 26개 (영수증 일부, 강의계획서 DOC022, 장학금 규정, 연구실적서 12개) | 이름 없는 기본 벡터 | `text` (표는 `행, 열 = 값`) | `doc_id` · `doc_type` · `owner_id` |

- 둘 다 Ollama `bge-m3` 로 임베딩되어 같은 질의 벡터, 같은 cosine 점수로 비교할 수 있다.
- `searchDocs(query, { docIds, docTypes, ownerIds, fileNames, limit })`: 두 컬렉션을 함께 검색해 점수순으로 합친다. 같은 문서의 같은 본문이 양쪽에 있으면 하나만 남긴다.
- `scrollDocs(filter)`: 필터에 맞는 청크를 두 컬렉션에서 모두 가져온다 (`collection` 필드로 구분). **같은 문서가 양쪽에 있을 수 있으므로 금액 합산 같은 집계는 문서(`docId`)당 한 컬렉션만 써야 한다.**
- 필터와 결과 메타데이터(`docId` · `docType` · `ownerId` · `title`)는 46개 문서 전체가 있는 RDB `public.documents` 를 기준으로 맞춘다. `file_path` 의 파일명이 `documents.file_name`, `pdf_documents.source` 와 같다.

- SQL/Cypher 값은 파라미터 바인딩으로 넘긴다. `trino-client` 는 바인딩이 없어서 문자열 값은 `literal()` 로 이스케이프한다.
- 접속 정보는 `datasources/config.ts` 의 기본값을 쓰고, 바꿀 때만 `.env` 에 설정한다 (`.env.example` 참고).

## 3. 실행 · 테스트

```bash
# 컨테이너(루트) 와 호스트 Ollama(bge-m3, qwen3:4b) 가 떠 있어야 한다
npx @langchain/langgraph-cli dev     # http://localhost:2024 (Studio 에서 graph 확인)
npm run dev                          # http://localhost:3000 (채팅 UI)
```

채팅에서 질문 앞에 접두어를 붙이면 router 판단을 건너뛰고 해당 저장소로 바로 보낸다.

| 접두어 | 경로 | 예 |
| --- | --- | --- |
| `/graph` | 온톨로지 | `/graph 홍길동` |
| `/sql` | RDB | `/sql 운영체제` |
| `/doc` | Qdrant | `/doc 휴학 최대 기간` |
| `/lake` | Iceberg | `/lake` |
| `/chat` | LLM | `/chat 안녕` |

### 1단계 검증 결과 (graph 를 직접 `invoke`)

| 질문 | route | 결과 (데모 기대값과 일치) |
| --- | --- | --- |
| 컴공 홍길동 지도교수님과 공동연구하는 교수님들은? | graph | ADVISED_BY → P01 김철수 (COLLABORATES_WITH P09·P04 는 2-hop 이라 2단계에서) |
| 홍길동 학생 정보 | rdb | 동명이인 S2023001(컴공), S2022015(경영) 둘 다 조회 |
| 정해진 교수 정보 알려줘 | rdb | 1995-03-01 ~ 2025-02-28 (퇴직) |
| 휴학은 최대 몇 년까지 할 수 있어? | vector | 학칙 제20조 1순위 (score 0.71) |
| 인공지능 연구하는 교수님 중에 이번 학기 강의하는 분은? | graph | RESEARCHES ← P01·P02·P09 (PDF 유래 관계) |
| 홍길동 학생 변경 이력 보여줘 | lake | Iceberg CDC 행 |

`langgraph-cli dev` 서버로 띄워서 확인한 것은 아니고, chat(LLM) 경로는 기존 코드 그대로라 실행하지 않았다.

## 4. Router 설계안 (2단계, 미구현)

데모 질문 12개 중 11개가 `온톨로지 → RDB → PDF` 처럼 **여러 저장소를 차례로 조회**한다.
저장소 하나만 고르는 분류기로는 부족하므로 아래 흐름을 제안한다.

```text
① entity_resolver (항상 먼저) → ② clarify (필요 시 되묻기) → ③ planner
  → ④ 정해진 쿼리 템플릿 실행 (graph / sql / doc_search / doc_aggregate / lake)
  → ⑤ synthesizer (LLM 으로 답 문장 생성)
```

### 라우팅 조건

규칙(키워드 + 엔티티)을 먼저 적용하고, 애매할 때만 LLM 으로 분류한다.

| 조건 | 경로 | 데모 질문 |
| --- | --- | --- |
| 같은 이름 엔티티가 여럿이고 학과·학번 단서 없음 | clarify (LangGraph `interrupt`) | 홍길동 학생의 교수님 근속 기간은? |
| 사람 엔티티 없음 + 규정·학칙·기준·최대 | doc_search, `rule_*` 문서로 필터 | 휴학은 최대 몇 년까지? |
| 관계어 (지도교수, 공동연구, 연구하는, 들었던, 가르치는, 거주) | graph 로 ID 탐색 → sql 로 속성 조회 | 공동연구 교수 재직기간, 운영체제 교수 근속 |
| 사람 + 금액·총합·얼마·영수증·장학금 | sql(문서 목록) → Qdrant **scroll** 전체 집계 (top-k 아님) | 이서연 기숙사 영수증 총합 |
| 규정대로? / 이상한 점? / 제대로 반영? | 위 집계 + 규정 doc_search + 대조 | 위약금 규정, 보증금 중복 수납 |
| 이력 · 변경 내역 | lake | (감사 용도) |

### 해석 규칙

- "이번 학기" = 기준일 2026-12-08 → 2026-2학기, "다음 학기" = 2027-1학기
- "컴공" 같은 학과 약어 → 별칭 사전으로 학과 ID 에 매핑
- 근속 기간: `retire_date` 가 있으면 그날까지만 계산 (정해진 교수 함정)
- 환불 영수증 금액은 음수로 합산
- 기간 언급 없는 금액 질문은 전체 합계 + 학기별 소계를 함께 보여준다

### 원칙

- SQL/Cypher 를 LLM 이 자유롭게 작성하지 않는다. 시나리오별 **파라미터 쿼리 템플릿**을 고르게 한다 (4B 모델에서 정확도·속도 확보).
- LLM 은 애매한 질문 분류와 최종 답변 문장 생성에만 쓴다.
- 숫자·속성의 정답은 RDB, 관계 탐색은 온톨로지, 비정형 본문은 Qdrant, 이력·원천 보관은 Iceberg.

### 다음 구현 순서 (하나씩)

1. entity_resolver + clarify (학과 별칭, 동명이인 되묻기)
2. planner + 쿼리 템플릿 (데모 12개 시나리오)
3. doc_aggregate (영수증 금액 집계)
4. synthesizer (LLM 답변 생성)

## 5. 데이터 현황 · 주의점 (2026-12-09 확인)

| 저장소 | 내용 |
| --- | --- |
| postgres_consumer `public.*` | 데모 스키마 12개 테이블 (CDC 복제). 주민번호·전화번호는 마스킹됨 |
| postgres_consumer `pdf.*` | PDF 파이프라인 작업 DB. 46개 문서 모두 SUCCESS, 청크 120개 |
| Neo4j | 데모 그래프 (Student, Professor, Offering, Document, ResearchTopic …) + 관계마다 `source`(RDB / PDF(연구실적서)) |
| Qdrant `documents` | 파이프라인 결과. named vector `dense`(1024, Cosine) |
| Qdrant `pdf_documents` | 실습 적재분 26개 문서 76청크. 기본 벡터(1024, Cosine) + 업무 메타데이터 payload |
| Iceberg `iceberg.pdf.document_chunks` | 청크 원문 120개 (재임베딩 원천) |
| Iceberg `iceberg.cdc.*` | CDC 원본 복제. 현재 스냅샷(`__op = r`)만 있음 |

알려진 문제 (데이터는 수정하지 않았고 코드에서 우회):

1. **Qdrant `documents` 에 이전 실행의 Point 가 남아 있음** — 360개 중 현재 유효 120개. `pdf.documents` 의 SUCCESS 문서 ID 로 필터링해서 우회 (`vector.ts` 의 `activeDocumentIds`). 정리하려면 고아 Point 삭제 필요.
2. **Qdrant `documents` payload 에 `doc_type` · `owner_id` · 금액 · 학기가 없음** — 데모는 이 필드를 전제로 한다 (`pdf_documents` 에는 `doc_type` · `owner_id` 만 있음). 지금은 RDB `documents.file_path` 의 파일명 ↔ Qdrant `file_name` 으로 연결. 영수증 금액(환불 음수 포함)은 질의 시 LLM 으로 뽑기보다 적재 단계에서 추출해 payload 에 넣는 것이 확실하다.
3. **Neo4j 에 예전 직무/기술 실습 데이터(Company, Job, Skill, `id` 없는 Course)가 섞여 있음** — `id` 가 있는 노드만 사용해서 우회.
4. **Qdrant `pdf_documents` 는 46개 중 26개 문서만 있다** — 학칙·생활관 규정 등은 `documents` 에만 있으므로 두 컬렉션을 함께 검색한다.
5. **문서 내용만으로 찾는 의미 검색은 비슷한 양식의 문서끼리 순위가 섞인다** — 예: "인공지능 강의 평가 방법" 은 인공지능 강의계획서(DOC022)가 4위. 그래프로 `doc_id` 를 먼저 찾고 `docIds` 필터로 좁히는 경로(2단계)가 필요하다.
