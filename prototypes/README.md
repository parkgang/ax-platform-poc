# prototypes

본 프로젝트를 만들기 전에 구성 요소를 하나씩 따로 검증한 코드입니다. 지금은 모두 `services/`, `apps/` 에 합쳐져 있고, 여기 있는 코드는 **본 프로젝트와 연결되어 있지 않습니다** (루트 `compose.yaml`·`Makefile` 이 읽지 않음). 구성 요소 하나만 떼어 보고 싶을 때 참고용으로 둡니다.

| 프로토타입 | 검증한 것 | 본 프로젝트에서 이어진 곳 |
| --- | --- | --- |
| [01-postgres-playground](01-postgres-playground/README.md) | Postgres 컨테이너, CRUD, 볼륨 영속성 | `services/postgres` |
| [02-debezium](02-debezium/README.md) | Kafka 없이 Debezium Server 단독 CDC | `services/debezium` |
| [03-seaweedfs](03-seaweedfs/README.md) | SeaweedFS S3 호환 오브젝트 스토리지 | `services/iceberg` (PDF·Iceberg 저장소) |
| [04-iceberg](04-iceberg/README.md) | Iceberg 테이블 + Trino 조회 | `services/iceberg` |
| [05-airflow](05-airflow/README.md) | Airflow 기동, 기본 DAG | `services/airflow` |
| [06-qdrant-rag](06-qdrant-rag/README.md) | PDF 파싱·임베딩 → Qdrant 검색 → LLM 답변 | `services/pdf-embedding`, `services/qdrant` |
| [07-ontology-rag](07-ontology-rag/README.md) | Neo4j 온톨로지 기반 RAG | `services/ontology`, `apps/chat/backend` |
| [08-assistant-ui](08-assistant-ui/README.md) | assistant-ui + LangGraph 채팅 | `apps/chat` |

## 실행할 때 주의

- 각 폴더에서 따로 띄웁니다: `cd prototypes/02-debezium && docker compose up -d`
- 본 프로젝트와 포트(5432, 8080, 6333, 7687 등)가 겹칩니다. 먼저 루트에서 `make down` 하세요.
- `.env` 는 커밋하지 않고 예시만 둡니다. 실행 전에 복사하세요.
  - `05-airflow`, `06-qdrant-rag`: `cp .env.example .env`
  - `08-assistant-ui`: `cp .env.example .env && cp .env.local.example .env.local` (README 의 OpenAI 키 안내는 스타터 템플릿 원문이고, 실제로는 Ollama 를 씁니다)
- `06-qdrant-rag/data/pdf/` 는 비어 있습니다. PDF 는 `services/qdrant/data/pdf` 에서 가져다 넣으세요.
- 합치기 전 시점 그대로라 버전·설정이 본 프로젝트와 다를 수 있습니다. 최신 동작은 `services/`, `apps/` 기준으로 보세요.
