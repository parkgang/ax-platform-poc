# Ontology (Neo4j)

○○대학교의 학생·교수·과목·기숙사·문서·연구분야를 **관계 그래프**로 저장합니다. LangGraph 에이전트가 "누구의 지도교수", "어떤 분반을 들었나", "공동연구자", "선수과목" 같은 관계를 여기서 찾고, 숫자·속성은 RDB 에서 확인합니다.

```text
Neo4j (ontology-neo4j)  ◀── post_start 훅: cypher-shell -f seed/university.cypher (MERGE 라 반복 실행 안전)
     ▲
     └── LangGraph 에이전트 (apps/chat/backend/datasources/graph.ts)
```

## 1. 실행 · 접속

루트에서 `make up` 하면 `neo4j` 가 뜬 뒤 compose `post_start` 훅이 컨테이너 안의 `cypher-shell` 로 시드를 적재합니다. 적재가 끝나야 healthy 가 됩니다. 이 디렉터리에서 `docker compose up -d` 로 단독 실행할 수도 있습니다.

> 공식 Neo4j 이미지에는 Postgres 의 `/docker-entrypoint-initdb.d` 같은 시드 훅이 없어서 이렇게 합니다. `post_start` 는 Docker Compose 2.30 이상이 필요합니다.

| 서비스 | 주소 |
| --- | --- |
| Neo4j Browser | http://localhost:7474 (`bolt://localhost:7687`, neo4j / password123) |

시드 파일(`scripts/seed/`)은 컨테이너에 읽기 전용으로 마운트됩니다. 시드를 바꿨다면 컨테이너를 다시 만들어야 훅이 다시 돕니다(설정이 같으면 `make up` 만으로는 재생성되지 않습니다). 기존 노드까지 지우려면 `make reset` 을 씁니다.

```bash
docker compose up -d --force-recreate --wait neo4j
```

적재 결과 점검: Browser 에 `scripts/inspect_ontology.cypher` 를 붙여 넣거나, 호스트에서 `NEO4J_URI=bolt://localhost:7687 python scripts/inspect_ontology.py`.

## 2. 대학교 데모 그래프 (`scripts/seed/university.cypher`)

노드는 `id` + `name` 만 갖고, 상세 속성(임용일, 금액 등)은 RDB 에 있습니다. 관계마다 출처 `source` 가 붙습니다 (`RDB` 또는 `PDF(연구실적서)`).

### 노드 (175개)

| Label | 개수 | id 예 |
| --- | --- | --- |
| University | 1 | `UNIV` |
| College | 3 | `C01` |
| Department | 4 | `D01` (컴퓨터공학과) |
| Professor | 12 | `P01` |
| Student | 40 | `S2023001` |
| Course | 16 | `CS101` |
| Offering (개설 분반) | 26 | `O01` |
| Dorm | 2 | `DM1` |
| Document (PDF) | 46 | `DOC001` |
| ResearchTopic | 25 | `T:인공지능` |

### 관계 (399개)

| 관계 | 방향 | 개수 | 출처 |
| --- | --- | --- | --- |
| `PART_OF` | Department → College | 4 | RDB |
| `BELONGS_TO` | Professor/Student → Department | 52 | RDB |
| `ADVISED_BY` | Student → Professor (지도교수) | 40 | RDB |
| `OFFERED_BY` | Course → Department | 16 | RDB |
| `OFFERING_OF` | Offering → Course | 26 | RDB |
| `TEACHES` | Professor → Offering | 26 | RDB |
| `ENROLLED_IN` | Student → Offering | 125 | RDB |
| `PREREQUISITE_OF` | Course → Course (선수과목) | 10 | RDB |
| `LIVES_IN` | Student → Dorm (`year`, `semester` 속성) | 16 | RDB |
| `HAS_DOCUMENT` | Student/Professor/Offering → Document | 43 | RDB |
| `GOVERNED_BY` | Dorm/University → Document (규정) | 4 | RDB |
| `RESEARCHES` | Professor → ResearchTopic | 31 | PDF(연구실적서) |
| `COLLABORATES_WITH` | Professor → Professor (공동연구) | 6 | PDF(연구실적서) |

### 조회 예시

```cypher
// 컴공 홍길동(S2023001)의 지도교수와 그 공동연구자
MATCH (s:Student {id:'S2023001'})-[:ADVISED_BY]->(p:Professor)-[:COLLABORATES_WITH]-(c:Professor)
RETURN p.name, collect(c.name)

// CS301 을 듣기 위한 선수과목 체인
MATCH path = (pre:Course)-[:PREREQUISITE_OF*]->(:Course {id:'CS301'})
RETURN path

// 라벨별 개수
MATCH (n) RETURN labels(n) AS label, count(*) ORDER BY label
```

## 3. 디렉터리

```text
ontology/
├── scripts/
│   ├── seed/university.cypher    # 대학교 그래프 (한 줄에 Cypher 문 하나)
│   ├── inspect_ontology.py       # 노드·관계·출처별 개수 출력
│   └── inspect_ontology.cypher   # Browser 에서 붙여 넣는 점검 쿼리 모음
├── docker-compose.yml            # neo4j (+ post_start 시드 적재)
└── requirements.txt              # inspect_ontology.py 용
```

## 4. 참고

- Neo4j 의 Label/Relationship 으로 표현한 지식 그래프입니다. OWL/RDF 표준 온톨로지나 추론 엔진은 아닙니다.
- Neo4j healthcheck 는 10초마다 `cypher-shell`(JVM)을 띄웁니다. 메모리가 부족하면 이 프로세스가 쌓여 CPU 를 많이 쓸 수 있습니다.
- 데이터 삭제: `make reset` (볼륨 `neo4j_data` 삭제) 후 다시 기동하면 시드가 다시 들어갑니다.
