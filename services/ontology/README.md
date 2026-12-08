# Ontology RAG

Neo4j 기반 지식 그래프(Ontology)를 구축하고, LLM이 해당 데이터를 참고하여 질문에 답변하는 컨셉 프로젝트입니다.

기업, 직무, 기술, 교육 과정 간의 관계를 그래프로 표현하고, Cypher를 이용해 데이터를 탐색합니다. 이후 FastAPI를 통해 조회한 온톨로지 데이터를 LLM에 전달하여 데이터에 근거한 답변을 생성합니다.

## 1. 프로젝트 소개

### 구현 목적

단순히 LLM에 질문하는 것이 아니라, **정의된 지식과 데이터 간의 관계를 기반으로 답변하는 AI 시스템**을 구현합니다.

예를 들어 다음과 같은 질문을 처리할 수 있습니다.

> 데이터 엔지니어가 되려면 어떤 기술을 배워야 하고, 어떤 교육 과정을 수강하면 좋을까?

일반적인 LLM은 학습된 지식을 바탕으로 답변하지만, 이 프로젝트에서는 다음 과정을 거칩니다.

1. Neo4j에서 데이터 엔지니어 직무를 조회합니다.
2. 해당 직무에 연결된 필수 기술을 조회합니다.
3. 각 기술을 가르치는 교육 과정을 조회합니다.
4. 조회한 데이터를 LLM에 전달합니다.
5. LLM이 실제 온톨로지 데이터를 근거로 답변합니다.

### 전체 아키텍처

```text
                       사용자 질문
                           │
                           ▼
                    ┌─────────────┐
                    │  FastAPI    │
                    │  API Server │
                    └──────┬──────┘
                           │
                           ▼
                    ┌─────────────┐
                    │ Ontology    │
                    │ Query       │
                    └──────┬──────┘
                           │
                           ▼
                    ┌─────────────┐
                    │   Neo4j     │
                    │ Knowledge   │
                    │ Graph       │
                    └──────┬──────┘
                           │
                      조회된 데이터
                           │
                           ▼
                    ┌─────────────┐
                    │   Ollama    │
                    │     LLM     │
                    └──────┬──────┘
                           │
                           ▼
                     AI 답변 반환
```

## 2. 기술 스택

| 구분            | 기술             | 용도                              |
| --------------- | ---------------- | --------------------------------- |
| Knowledge Graph | Neo4j            | 온톨로지 데이터 저장 및 관계 탐색 |
| Query Language  | Cypher           | 그래프 데이터 조회                |
| Backend         | Python / FastAPI | API 서버 및 데이터 조회           |
| LLM Runtime     | Ollama           | 로컬 LLM 실행                     |
| LLM Model       | Qwen2.5 3B       | 자연어 질문 및 답변 생성          |
| Infrastructure  | Docker Compose   | Neo4j 및 API 컨테이너 관리        |

Ollama는 macOS에서 직접 실행하고, Neo4j와 FastAPI는 Docker Compose로 실행합니다.

## 3. 데이터 모델

현재 프로젝트에서는 기업, 직무, 기술, 교육 과정의 관계를 표현합니다.

### Node (Entity)

| Label   | 설명      | 예시                           |
| ------- | --------- | ------------------------------ |
| Company | 기업      | 네이버, 카카오                 |
| Job     | 직무      | 백엔드 개발자, 데이터 엔지니어 |
| Skill   | 기술      | Python, SQL, PostgreSQL        |
| Course  | 교육 과정 | Python 데이터 엔지니어링 과정  |

### Relationship

| Relationship | 시작 노드 | 대상 노드 | 설명                        |
| ------------ | --------- | --------- | --------------------------- |
| HAS_ROLE     | Company   | Job       | 기업이 보유한 직무          |
| REQUIRES     | Job       | Skill     | 직무에 필요한 기술          |
| TEACHES      | Course    | Skill     | 교육 과정에서 가르치는 기술 |
| RELATED_TO   | Skill     | Skill     | 기술 간 연관 관계           |

### 데이터 관계 예시

```text
Company
  │
  └── HAS_ROLE
         │
         ▼
        Job
         │
         └── REQUIRES
                │
                ▼
               Skill
                ▲
                │
             TEACHES
                │
              Course
```

초기 데이터 기준:

- Company: 2개
- Job: 2개
- Skill: 6개
- Course: 3개
- 전체 Node: 13개
- 전체 Relationship: 14개

## 4. 프로젝트 실행 방법

### 사전 요구 사항

- Docker Desktop
- Homebrew
- Python (로컬 개발 시)
- Ollama

### 1) Ollama 설치 및 모델 다운로드

macOS에서 실행합니다.

```bash
brew install ollama
```

Ollama 실행:

```bash
ollama serve
```

새 터미널에서 모델 다운로드:

```bash
ollama pull qwen2.5:3b
```

모델 실행 확인:

```bash
ollama list
```

### 2) Docker Compose 실행

프로젝트 루트에서 실행합니다.

```bash
docker compose up -d --build
```

컨테이너 상태 확인:

```bash
docker compose ps
```

로그 확인:

```bash
docker compose logs -f
```

### 3) 온톨로지 데이터 적재

초기 데이터를 Neo4j에 적재합니다.

```bash
docker compose exec ontology-api python scripts/init_ontology.py
```

정상적으로 실행되면 Company, Job, Skill, Course 노드와 관계가 생성됩니다.

이어서 `scripts/seed/university.cypher`의 대학교 데모 그래프(College, Department, Professor, Student, Course, Offering, Dorm, Document, ResearchTopic 등 노드 175개, 관계 399개)도 함께 적재됩니다. 이 데이터의 `Course`는 `id` 속성을 가지며 `Skill`과 연결되지 않으므로 기존 직무/기술 API 결과에는 섞이지 않습니다. 스크립트는 이미지에 포함되므로 파일을 바꾼 뒤에는 `docker compose up -d --build`로 다시 빌드해야 합니다.

초기화 스크립트는 `MERGE`를 사용하므로 동일한 데이터를 반복 실행해도 중복 생성되지 않도록 구성합니다.

### 4) 서비스 접속

| 서비스        | 주소                           | 용도               |
| ------------- | ------------------------------ | ------------------ |
| FastAPI       | http://localhost:8000          | API 서버           |
| Swagger UI    | http://localhost:8000/docs     | API 테스트         |
| Neo4j Browser | http://localhost:7474/browser/ | 그래프 데이터 조회 |
| Ollama        | http://localhost:11434         | 로컬 LLM           |

Neo4j Browser 로그인 정보:

```text
Connect URL: bolt://localhost:7687
Username: neo4j
Password: password123
```

## 5. 주요 기능 및 테스트

### 5.1 온톨로지 데이터 직접 조회

Neo4j Browser에 접속한 후 Cypher 쿼리를 실행합니다.

**전체 노드 및 관계 조회**

```cypher
MATCH (a)-[r]->(b)
RETURN a, r, b
```

이 쿼리를 실행하면 기업, 직무, 기술, 교육 과정 간의 연결 관계를 그래프로 확인할 수 있습니다.

**직무별 요구 기술 조회**

```cypher
MATCH (j:Job)-[:REQUIRES]->(s:Skill)
RETURN j.name AS job, collect(s.name) AS skills
```

**특정 기술을 가르치는 교육 과정 조회**

```cypher
MATCH (c:Course)-[:TEACHES]->(s:Skill {name: 'Python'})
RETURN c.name AS course, s.name AS skill
```

**직무에 필요한 기술과 교육 과정 연결**

```cypher
MATCH (j:Job {name: '데이터 엔지니어'})-[:REQUIRES]->(s:Skill)<-[:TEACHES]-(c:Course)
RETURN
    j.name AS job,
    s.name AS required_skill,
    c.name AS recommended_course
ORDER BY required_skill
```

프로젝트의 `queries/` 디렉터리에 저장된 `.cypher` 파일을 활용하면 반복적인 데이터 검증이 편리합니다.

### 5.2 FastAPI Endpoint

FastAPI를 통해 온톨로지 데이터를 직접 조회할 수 있습니다.

| Method | Endpoint                                  | 설명                                   |
| ------ | ----------------------------------------- | -------------------------------------- |
| GET    | `/`                                       | API 서버 상태 확인                     |
| GET    | `/ontology/jobs/{job_name}/skills`        | 직무에 필요한 기술 조회                |
| GET    | `/ontology/skills/{skill_name}/courses`   | 기술을 가르치는 교육 과정 조회         |
| GET    | `/ontology/jobs/{job_name}/learning-path` | 직무 기반 학습 경로 조회               |
| POST   | `/ask`                                    | 온톨로지 데이터를 참고한 LLM 답변 생성 |

#### API 호출 예시

**API 서버 상태 확인**

```bash
curl http://localhost:8000/
```

**데이터 엔지니어 요구 기술 조회**

```bash
curl -G "http://localhost:8000/ontology/jobs/데이터 엔지니어/skills"
```

**Python 교육 과정 조회**

```bash
curl -G "http://localhost:8000/ontology/skills/Python/courses"
```

**데이터 엔지니어 학습 경로 조회**

```bash
curl -G "http://localhost:8000/ontology/jobs/데이터 엔지니어/learning-path"
```

정확한 요청 및 응답 스키마는 Swagger UI에서 확인할 수 있습니다.

http://localhost:8000/docs

### 5.3 LLM 질의

이 프로젝트의 최종 기능입니다.

`POST /ask` API를 호출하면 질문과 관련된 온톨로지 데이터를 조회한 뒤 Ollama에 전달합니다.

예시 질문:

```json
{
  "question": "데이터 엔지니어가 되려면 어떤 기술을 배워야 하고, 어떤 교육 과정을 수강하면 좋을까?"
}
```

호출 예시:

```bash
curl -X POST \
  "http://localhost:8000/ask" \
  -H "Content-Type: application/json" \
  -d '{
    "question": "데이터 엔지니어가 되려면 어떤 기술을 배워야 하고, 관련 교육 과정은 무엇인가?",
    "job_name": "데이터 엔지니어"
  }'
```

응답에는 LLM이 생성한 답변과 함께 실제 참고한 온톨로지 데이터(`ontology_data`)가 포함됩니다.

이를 통해 개발자는 다음을 검증할 수 있습니다.

- 질문에 맞는 온톨로지 데이터가 조회되었는가?
- 직무와 기술 간의 관계가 올바르게 연결되었는가?
- 기술과 교육 과정 간의 관계가 올바르게 조회되었는가?
- LLM이 실제 조회 데이터를 참고하여 답변했는가?

## 6. 개발자 테스트 및 데이터 검증

### Neo4j 노드 개수 확인

```cypher
MATCH (n)
RETURN labels(n) AS label, count(n) AS count
ORDER BY label
```

### Neo4j 관계 개수 확인

```cypher
MATCH ()-[r]->()
RETURN type(r) AS relationship, count(r) AS count
ORDER BY relationship
```

### 모든 노드의 name 속성 확인

```cypher
MATCH (n)
WHERE n.name IS NULL
RETURN n
```

### 관계가 없는 노드 확인

```cypher
MATCH (n)
WHERE NOT (n)--()
RETURN n
```

### API 로그 확인

```bash
docker compose logs -f ontology-api
```

### Neo4j 로그 확인

```bash
docker compose logs -f neo4j
```

## 7. 프로젝트 구조

```text
ontology-rag/
│
├── app/
│   ├── main.py              # FastAPI 엔트리 포인트
│   ├── database.py          # Neo4j 연결 관리
│   ├── ontology.py          # 온톨로지 조회 로직
│   └── llm.py               # Ollama LLM 연동
│
├── scripts/
│   ├── init_ontology.py     # 초기 온톨로지 데이터 적재
│   └── inspect_ontology.py  # 데이터 검증 스크립트
│
├── queries/
│   ├── 01-inspect-nodes.cypher
│   ├── 02-inspect-relationships.cypher
│   ├── 03-company-jobs.cypher
│   ├── 04-job-skills.cypher
│   ├── 05-course-skills.cypher
│   └── 06-learning-path.cypher
│
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
└── README.md
```

## 8. 서비스 종료

컨테이너 종료:

```bash
docker compose down
```

컨테이너와 함께 데이터 볼륨까지 삭제하려면:

```bash
docker compose down -v
```

**주의:** `-v` 옵션은 Neo4j에 저장된 데이터까지 삭제하므로 주의해야 합니다.

---

## 9. 프로젝트에서 확인할 핵심 개념

| 개념                | 구현 내용                                      |
| ------------------- | ---------------------------------------------- |
| Ontology            | 기업, 직무, 기술, 교육 과정의 개념과 관계 정의 |
| Knowledge Graph     | Neo4j를 이용한 노드 및 관계 데이터 표현        |
| Cypher              | 그래프 데이터 탐색 및 관계 조회                |
| Graph Traversal     | 여러 단계의 관계를 탐색하여 연관 데이터 검색   |
| LLM                 | 자연어 질문을 이해하고 답변 생성               |
| Grounded Generation | 실제 조회된 데이터를 근거로 답변 생성          |

### 참고 사항

현재 프로젝트는 Neo4j의 Label과 Relationship을 활용하여 온톨로지 개념을 표현한 지식 그래프 실습입니다.

OWL/RDF 표준을 기반으로 한 정식 온톨로지 구축이나 추론 엔진을 구현한 것은 아닙니다.

추후 RDF, OWL, Protégé, SPARQL 등을 추가하여 표준 온톨로지 및 추론 기능으로 확장할 수 있습니다.
