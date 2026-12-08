# ax-platform-poc
AX 플랫폼 컨셉 프로젝트. 정형/비정형 데이터 가공, CDC, 데이터 레이크, 온톨로지, RAG, LangGraph

## 로컬 실행

Docker Compose v2.20 이상이 필요합니다. 루트의 `compose.yaml`이 `services/*/`의 compose 파일을 `include`로 묶어서 하나의 프로젝트로 실행합니다.

```bash
make up                 # 전체 기동 (초기화 작업 포함, healthy 될 때까지 대기)
make up s="qdrant"      # 특정 서비스만 기동
make ps                 # 상태 확인
make logs s=debezium-server
make down               # 중지 (데이터 유지)
make reset              # 볼륨까지 삭제 후 처음부터 다시 기동
```

기동 순서와 초기화 작업은 각 서비스의 compose 파일에 정의되어 있습니다.

- `seaweedfs` → `seaweedfs-init`(warehouse 버킷 생성) → `iceberg-rest` → `debezium-server`
- `neo4j` → `ontology-init`(온톨로지 시드 적재) → `ontology-api`
- `airflow-postgres`/`airflow-redis` → `airflow-init` → airflow 컴포넌트
- `postgres_consumer`/`seaweedfs`/`iceberg-rest` → `pdf-embedding-init`(pdf 스키마·버킷·Iceberg 테이블, 시드 PDF 46개 업로드) → `pdf-embedding-worker`

각 서비스 디렉터리에서 `docker compose up -d`로 단독 실행할 수도 있습니다. debezium은 iceberg를 함께 포함합니다.

| 서비스 | 주소 |
| --- | --- |
| Airflow | http://localhost:8080 |
| Trino | http://localhost:8081 |
| SeaweedFS Volume | http://localhost:8082 |
| Iceberg REST | http://localhost:8181 |
| SeaweedFS S3 | http://localhost:8333 |
| Ontology API | http://localhost:8000 |
| Neo4j | http://localhost:7474 |
| Qdrant | http://localhost:6333 |
| Postgres (CDC 원본) | localhost:5432 |
| Postgres (consumer) | localhost:5433 |

PDF 임베딩 파이프라인(SeaweedFS → Airflow → Worker → Qdrant/Iceberg)은 [services/pdf-embedding/README.md](services/pdf-embedding/README.md) 를 참고하세요. 임베딩에 호스트 Ollama 의 `bge-m3` 를 사용합니다 (`ollama pull bge-m3`).
