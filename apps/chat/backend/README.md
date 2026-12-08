# LangGraph Backend (`agent.ts`)

사용자 질문에서 학생·교수·과목 등을 찾아(entity_resolver), 질문 조건에 맞는 **탐색 계획**을 골라 온톨로지(Neo4j) · RDB(postgres_consumer) · PDF(Qdrant) · 데이터 레이크(Iceberg)를 오가며 조회하고, 확정된 결론을 LLM 이 문장으로 전달한다.
기대하는 질의 흐름은 `대학교 AX 데모 데이터.zip` 의 `index.html`(예시 질문 12개)을 기준으로 한다.

- 1단계(완료): 저장소별 연결 + router 에서 각 저장소 호출 확인
- 2단계(완료): 조건별 router → 되묻기 / 탐색 계획 / 답변 합성. 데모 12개 질문 모두 기대 답과 일치

## 1. 구조

```text
backend/
├── agent.ts               # StateGraph: router → clarify | plan → synthesize | debug | chat
├── plans.ts               # 탐색 계획 (질문 조건 → 저장소 조회 순서 + 계산)
├── debug.ts               # /graph /sql /doc /lake 저장소 단독 조회 (테스트용)
├── lib/
│   ├── entities.ts        # entity_resolver: 이름·학번·학과 약칭 → ID, 동명이인 좁히기
│   ├── documents.ts       # PDF 본문 → 구조화 값 (영수증 3종, 장학금 증명서)
│   ├── time.ts            # 기준일 · 학기 · 근속 기간
│   └── trace.ts           # 탐색 과정 기록 (화면 표시 + LLM 근거)
└── datasources/
    ├── config.ts          # 접속 정보 · 모델 · 기준일 (환경변수, 기본값은 로컬 compose 기준)
    ├── rdb.ts             # postgres_consumer   (pg)
    ├── graph.ts           # Neo4j               (neo4j-driver)
    ├── vector.ts          # Qdrant + bge-m3     (@qdrant/js-client-rest, Ollama /api/embed) — documents + pdf_documents
    └── lake.ts            # Iceberg via Trino   (trino-client)
```

```text
START → router ─┬─ clarify ──────────────────────────────→ END   동명이인이면 되묻기 (다음 턴에 이어받음)
                ├─ plan ─→ synthesize ───────────────────→ END   탐색 과정 메시지 → 검증된 답변
                ├─ debug (/graph /sql /doc /lake) ────────→ END   저장소 단독 조회
                └─ chat ─────────────────────────────────→ END   일반 대화
```

### 한 질문이 처리되는 순서

1. **router / entity_resolver** — 질문 속 이름·학번·과목·연구분야·학과 약칭("컴공")을 RDB·그래프 사전으로 ID 로 바꾼다. 학과·학번 단서가 있으면 동명이인을 좁힌다.
2. **planner** — 질문 조건(키워드 + 찾은 엔티티 종류)으로 `plans.ts` 의 계획을 위에서부터 골라 첫 번째로 맞는 것을 쓴다. 학생 1명이 필요한 계획인데 동명이인이 남아 있으면 **clarify** 로 되묻는다.
3. **plan** — 계획에 정해진 파라미터 쿼리를 순서대로 실행한다. 앞 단계 결과(ID)가 다음 단계 필터가 된다. 숫자 계산(합계, 근속, 규정 대조)도 여기서 끝내고 **핵심 결론** 문장을 확정한다. 탐색 과정은 먼저 채팅에 표시된다.
4. **synthesize** — LLM 이 핵심 결론 + 근거로 답 문장을 쓴다. 답에 근거에 없는 숫자가 있거나 결론의 금액이 빠지면 LLM 답을 버리고 확정된 결론으로 답한다 (숫자 근거 검사).

## 2. 라우팅 조건 (탐색 계획)

위에서부터 먼저 맞는 계획을 쓴다. 어느 것에도 맞지 않으면 엔티티가 있을 때 `explore`(주변 관계 + 관련 문서), 없으면 `chat`.

| 계획 | 조건 | 탐색 경로 | 데모 질문 |
| --- | --- | --- | --- |
| `course_prof_tenure` | 학생 + 과목 + 교수 + 근속/근무 | 온톨로지(수강 분반→담당교수) → RDB(임용·퇴직일) → 계산 | 컴공 홍길동이 들었던 운영체제 교수님은 몇 년 근무하셨어? |
| `collaborators` | (학생·교수) + 공동연구 | 온톨로지(지도교수→COLLABORATES_WITH) → RDB → 계산 | 컴공 홍길동 지도교수님과 공동연구하는 교수님들은 어느 학과고 얼마나 재직했어? |
| `course_evaluation` | (학생·교수·과목) + 평가 | 온톨로지(지도교수→분반) → RDB(이번 학기) → 온톨로지(강의계획서) → PDF(doc_id 필터 검색) | 컴공 홍길동 지도교수님이 이번 학기 가르치는 과목은 평가를 어떻게 해? |
| `penalty_check` | 학생 + 위약금/무단외박 | RDB(기대 건수) → PDF(영수증 전체) → PDF(규정) → 대조 | 이서연 학생 위약금은 규정대로 부과된 거야? |
| `dorm_anomaly` | 학생 + 기숙사/납부 + 이상/점검/정상 | 온톨로지(거주 이력) → RDB(관리비) → PDF(영수증) → PDF(규정) → 대조 | 이서연 학생 2학기 기숙사 납부 내역에 이상한 점 있어? |
| `dorm_sum` | 학생 + 기숙사/영수증 + 총/얼마/납부 | RDB(기대 건수) → PDF(영수증 **전체 scroll**, top-k 아님) → 합산 | 이서연 학생의 기숙사 영수증 총합은? / 컴공 홍길동 이번 학기 기숙사에 낸 돈은 총 얼마야? |
| `scholarship_check` | 학생 + 장학 | PDF(증명서) → RDB(등록금 감면) → PDF(규정) → 대조 | 박지우 학생 장학금이 등록금에 제대로 반영됐어? |
| `eligible_courses` | 학생 + 들을 수 있/수강 가능 | RDB(이수 내역) → 온톨로지(선수과목 그래프) → PDF(학칙) → 판단 | 이서연 학생이 다음 학기에 들을 수 있는 전공 과목은? |
| `research_teaching` | 연구분야 + 연구 (+ 강의) | 온톨로지(RESEARCHES, PDF 유래) → RDB(이번 학기 개설) | 인공지능 연구하는 교수님 중에 이번 학기 강의하는 분은? |
| `advisor_tenure` | 학생 + 교수 + 근속 | 온톨로지(지도교수) → RDB → 계산 | 홍길동 학생의 교수님 근속 기간은? (→ 되묻기) |
| `professor_tenure` | 교수 + 근속 | RDB → 계산 | 정해진 교수님은 몇 년 근무했어? |
| `rule_search` | 사람 없음 + 규정·기준·최대·몇 년 … | PDF(규정 문서만 검색, 1위와 점수 차 큰 결과 제외) | 휴학은 최대 몇 년까지 할 수 있어? |
| `explore` | 위에 안 맞고 엔티티 있음 | 온톨로지(주변 관계) → PDF(소유자 필터 검색) | 박지우 학생에 대해 알려줘 |

### 해석 규칙

- **기준일**: `AS_OF_DATE`(없으면 오늘). 데모 데이터 기준일은 2026-12-08. "이번 학기" = 2026-2, "다음 학기" = 2027-1
- **현재 학기**: 3~8월 1학기, 9~2월 2학기 / **납부일 학기**: 2~7월 1학기, 8~12월 2학기 (입사 전 2월·8월에 납부)
- **근속**: 퇴직자는 `retire_date` 까지, 마지막 날 포함 (정해진 교수 1995-03-01 ~ 2025-02-28 = 30년)
- **영수증**: 수납영수증(표의 학기 표기) · 카드전표 · 환불확인서(학기는 거래일로 추정, 환불은 음수). 같은 문서가 두 컬렉션에 있으면 `documents` 쪽을 쓴다
- **학과 약칭**: 컴공 · 전자(과) · 경영 · 국문(과) → `lib/entities.ts` 의 `DEPT_ALIASES`
- **되묻기 답변**: 학과명/약칭 · 학번 · "첫 번째" 로 고를 수 있다

### 원칙

- SQL/Cypher 는 LLM 이 쓰지 않는다. 계획마다 **파라미터 쿼리**를 정해 둔다 (작은 모델로도 정확·빠름).
- 숫자 계산과 판정은 코드로 끝내고 **핵심 결론**을 확정한다. LLM 은 문장만 다듬는다.
- 숫자·속성의 정답은 RDB, 관계 탐색은 온톨로지, 비정형 본문은 Qdrant, 이력·원천 보관은 Iceberg.

## 3. 모델

| 용도 | 기본값 | 환경변수 | 비고 |
| --- | --- | --- | --- |
| 질의 임베딩 | `bge-m3` | `EMBEDDING_MODEL` | 파이프라인과 같아야 함 |
| 답변 합성 | `qwen2.5:3b` | `SYNTH_MODEL` | 3~6초. 토큰 스트리밍은 끄고 숫자 검사 후 내보낸다 |
| 일반 대화 | `qwen2.5:3b` | `CHAT_MODEL` | |

설치된 `qwen3:4b` 는 **Thinking 전용 파인튜닝**(`general.finetune = Thinking`)이라 `think: false` / `/no_think` 로도 추론을 끌 수 없다. 짧은 답 하나에 내부 추론 1,700~1,800 토큰, 80~90초가 걸려서 기본값에서 뺐다.

## 4. 실행 · 테스트

```bash
# 컨테이너(루트) 와 호스트 Ollama(bge-m3, qwen2.5:3b) 가 떠 있어야 한다
npx @langchain/langgraph-cli dev --no-browser   # http://localhost:2024 (코드 바꾸면 자동 재시작)
npm run dev                                      # http://localhost:3000 (채팅 UI)
```

`langgraph-cli dev` 주요 옵션: `-p` 포트(기본 2024), `--no-browser` Studio 자동 열기 끄기, `--no-reload` 자동 재시작 끄기, `-n` 워커 수(기본 10), `--tunnel` 외부 공개(Cloudflare). 그 밖의 명령: `build`/`up`/`dockerfile`(Docker 이미지로 배포), `deploy`(LangSmith 배포, beta).
Studio(`https://smith.langchain.com/studio?baseUrl=http://localhost:2024`)에서 노드 그래프와 상태(`resolved`, `conclusions`, `facts`)를 단계별로 볼 수 있다.

채팅에서 질문 앞에 접두어를 붙이면 router 판단을 건너뛰고 해당 저장소 결과를 그대로 본다.

| 접두어      | 경로                | 예               |
| -------- | ----------------- | --------------- |
| `/graph` | 온톨로지 1-hop 관계     | `/graph 김민준`    |
| `/sql`   | RDB 기본 정보         | `/sql 운영체제`     |
| `/doc`   | Qdrant 검색 (두 컬렉션) | `/doc 휴학 최대 기간` |
| `/lake`  | Iceberg CDC 이력    | `/lake 홍길동`     |
| `/chat`  | LLM               | `/chat 안녕`      |

### 검증 결과 (2026-12-09, `AS_OF_DATE=2026-12-08`, LangGraph dev 서버 포함)

| 질문 | 계획 | 답 (데모 기대값과 일치) |
| --- | --- | --- |
| 홍길동 학생의 교수님 근속 기간은? → "컴퓨터공학과" | 되묻기 → advisor_tenure | 김철수 교수 18년 9개월 |
| 이서연 학생의 기숙사 영수증 총합은? | dorm_sum | 7건 3,880,000원 (2026-1 1,650,000 / 2026-2 2,230,000) |
| 컴공 홍길동 이번 학기 기숙사에 낸 돈은 총 얼마야? | dorm_sum | 1,825,000원 (환불 225,000원 반영) ※ |
| 이서연 학생 위약금은 규정대로 부과된 거야? | penalty_check | 규정대로 (제12조 15,000원 × 2회) |
| 이서연 학생 2학기 기숙사 납부 내역에 이상한 점 있어? | dorm_anomaly | 보증금 100,000원 중복 수납 의심 (관리비·식비 정상) |
| 컴공 홍길동 지도교수님이 이번 학기 가르치는 과목은 평가를 어떻게 해? | course_evaluation | 인공지능: 중간 30 / 기말 30 / 과제 20 / 팀 프로젝트 20 |
| 컴공 홍길동 지도교수님과 공동연구하는 교수님들은 …? | collaborators | 최유진(전자) 14년 3개월, 오세라(경영) 15년 9개월 |
| 컴공 홍길동이 들었던 운영체제 교수님은 몇 년 근무하셨어? | course_prof_tenure | 정해진 교수 30년 (퇴직일까지) |
| 이서연 학생이 다음 학기에 들을 수 있는 전공 과목은? | eligible_courses | 알고리즘·운영체제 가능, 인공지능 불가 |
| 인공지능 연구하는 교수님 중에 이번 학기 강의하는 분은? | research_teaching | 김철수(인공지능) |
| 박지우 학생 장학금이 등록금에 제대로 반영됐어? | scholarship_check | 정상 반영 (1,750,000원) |
| 휴학은 최대 몇 년까지 할 수 있어? | rule_search | 통산 3년 (학칙 제20조) |

※ LLM 이 영수증을 다시 더해 1,600,000원으로 틀리게 썼고, 숫자 근거 검사가 잡아서 확정 결론으로 답했다.

데모에 없지만 데이터에 들어 있는 케이스도 맞게 판단한다: 김민준(연속 거주, 보증금 없음 → 정상), 컴공 홍길동 근로장학금(규정상 등록금 감면과 무관 → 감면 0원 정상).

### **여러 데이터를 오가며 답하는 예시 질문**

| **질문**                           | **탐색 경로**                                                            | **결과**                |
| -------------------------------- | -------------------------------------------------------------------- | --------------------- |
| 이서연 학생 2학기 기숙사 납부 내역에 이상한 점 있어?  | 온톨로지(거주 기숙사) → RDB(관리비) → PDF(영수증 파싱) → PDF(식비 규정) → 직전 학기 거주 여부와 대조 | 보증금 중복 수납 의심          |
| 박지우 학생 장학금이 등록금에 제대로 반영됐어?       | PDF(장학증서) → RDB(등록금) → PDF(규정) → 대조                                  | 정상 반영                 |
| 최유진 교수님 공동연구자 중 이번 학기 강의하는 분 있어? | 온톨로지(공동연구) → RDB(이번 학기 개설 과목) → 근속 계산                                | 김철수 교수(18년 9개월)       |
| 홍길동 학생 지도교수님 과목은 평가를 어떻게 해?      | 되묻기("경영학과/컴퓨터공학과 중 누구?") → 온톨로지(지도교수·담당 과목) → PDF(강의계획서)             | 인공지능 30/30/20/20      |
| 홍길동 학생 다음 학기에 들을 수 있는 과목은?       | 되묻기 → RDB(이수 내역) → 온톨로지(선수과목)                                        | 알고리즘·운영체제 가능, 인공지능 불가 |
| 기숙사 무단외박하면 위약금 얼마야?              | PDF 규정 검색만                                                           | 조항 인용                 |


## 5. 저장소 연결 방식

MCP 서버 대신 **각 제품의 공식 클라이언트 라이브러리**를 LangGraph 프로세스 안에서 직접 호출한다.

| 저장소 | 접속 | 사용 라이브러리 | MCP 를 쓰지 않은 이유 |
| --- | --- | --- | --- |
| Neo4j (온톨로지) | `bolt://localhost:7687` | `neo4j-driver` (Neo4j 공식) | 공식 MCP(`neo4j/mcp`, Go)가 있으나 LLM 이 Cypher 를 직접 작성하는 방식이라 작은 모델로는 불안정. 실행 프로세스도 하나 늘어남 |
| Qdrant (벡터) | `http://localhost:6333`, 컬렉션 `documents` + `pdf_documents` | `@qdrant/js-client-rest` (공식) | 공식 MCP(`mcp-server-qdrant`)는 FastEmbed 임베딩만 지원 → 이미 적재된 bge-m3 벡터를 검색할 수 없음 |
| Postgres (consumer) | `localhost:5433/consumer` | `pg` (node-postgres, 사실상 표준) | 공식 reference MCP(`@modelcontextprotocol/server-postgres`)는 아카이브됨, 공식 후속 없음 |
| Iceberg | Trino `http://localhost:8081`, 카탈로그 `iceberg` | `trino-client` (trinodb 공식) | Trino 공식 MCP 없음 |

- 질의 임베딩은 파이프라인(`services/pdf-embedding/app/services/embedding_service.py`)과 같은 Ollama `/api/embed` + `bge-m3` 를 써야 벡터 공간이 맞는다.
- SQL/Cypher 값은 파라미터 바인딩으로 넘긴다. `trino-client` 는 바인딩이 없어서 문자열 값은 `literal()` 로 이스케이프한다.
- 접속 정보는 `datasources/config.ts` 의 기본값을 쓰고, 바꿀 때만 `.env` 에 설정한다 (`.env.example` 참고).

### Qdrant 컬렉션 2개를 함께 사용

| 컬렉션 | 적재 주체 | 문서 수 | 벡터 | 본문 필드 | 업무 메타데이터 |
| --- | --- | --- | --- | --- | --- |
| `documents` | `pdf-embedding-worker` 파이프라인 | 46개 (전체) | named `dense` | `content` (표는 Markdown) | 없음 |
| `pdf_documents` | `services/qdrant` 실습 | 26개 (영수증 일부, 강의계획서 DOC022, 장학금 규정, 연구실적서 12개) | 이름 없는 기본 벡터 | `text` (표는 `행, 열 = 값`) | `doc_id` · `doc_type` · `owner_id` |

- 둘 다 Ollama `bge-m3` 로 임베딩되어 같은 질의 벡터, 같은 cosine 점수로 비교할 수 있다.
- `searchDocs(query, { docIds, docTypes, ownerIds, fileNames, limit })`: 두 컬렉션을 함께 검색해 점수순으로 합친다. 같은 문서의 같은 본문이 양쪽에 있으면 하나만 남긴다.
- `scrollDocs(filter)`: 필터에 맞는 청크를 두 컬렉션에서 모두 가져온다 (`collection` 필드로 구분). 금액 합산은 `lib/documents.ts` 의 `loadDocTexts` 가 문서당 한 컬렉션(`documents` 우선)만 쓴다.
- 필터와 결과 메타데이터(`docId` · `docType` · `ownerId` · `title`)는 46개 문서 전체가 있는 RDB `public.documents` 를 기준으로 맞춘다. `file_path` 의 파일명이 `documents.file_name`, `pdf_documents.source` 와 같다.

## 6. 데이터 현황 · 주의점 (2026-12-09 확인)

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
2. **Qdrant payload 에 금액 · 학기가 없음** — 지금은 질의 때 영수증 본문을 정규식으로 파싱한다 (`lib/documents.ts`). 적재 단계에서 추출해 payload 에 넣으면 더 확실하고 빠르다.
3. **Neo4j 에 예전 직무/기술 실습 데이터(Company, Job, Skill, `id` 없는 Course)가 섞여 있음** — `id` 가 있는 노드만 사용해서 우회.
4. **Qdrant `pdf_documents` 는 46개 중 26개 문서만 있다** — 학칙·생활관 규정 등은 `documents` 에만 있으므로 두 컬렉션을 함께 검색한다.
5. **질문만으로 하는 의미 검색은 비슷한 양식의 문서끼리 순위가 섞인다** — 예: "인공지능 강의 평가 방법" 만으로는 DOC022 가 4위. 그래서 `course_evaluation` 은 그래프로 `doc_id` 를 먼저 찾고 `docIds` 필터로 검색한다.
6. **Neo4j healthcheck 가 10초마다 `cypher-shell`(JVM)을 띄운다** — 메모리가 부족해 스왑이 차면 JVM 이 10초 안에 끝나지 못하고 쌓여 CPU 를 300% 가까이 쓴다 (2026-12-09 관찰). 수동 조회도 `cypher-shell` 대신 드라이버로 하는 편이 가볍다.
7. **`iceberg-trino` 가 OOM 으로 종료됐다** (`OOMKilled=true`, exit 137, restart 정책 `no`, 2026-12-09 관찰) — 같은 시점 스왑 13GB 중 12GB 사용. 계획(Plan)들은 Trino 를 쓰지 않으므로 데모 질문에는 영향이 없고, `/lake` 만 `조회에 실패했습니다: ECONNREFUSED` 로 응답한다. 필요하면 `docker start iceberg-trino`.

### 한계

- 계획은 키워드 규칙으로 고른다. 데모와 비슷한 표현이 아니면 `explore`(넓게 모으기)나 `chat` 으로 빠질 수 있다. 다음 단계로 애매한 질문만 LLM 분류를 붙일 수 있다.
- `eligible_courses` 는 다음 학기 실제 개설 여부는 보지 않는다 (선수과목 충족만 판단).
- LLM 답에 근거 밖 해석(예: "성적 조건을 충족했기 때문에")이 섞일 수 있다. 숫자는 검사하지만 문장 의미는 검사하지 않는다.
