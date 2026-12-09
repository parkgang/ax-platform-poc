# Qdrant (벡터 DB) + 시드 PDF

| 구성 | 역할 |
| --- | --- |
| `docker-compose.yml` | 플랫폼의 Qdrant 컨테이너 (`qdrant`, :6333 REST / :6334 gRPC) |
| `data/pdf/` | **시드 PDF 46개** (○○대학교 영수증·장학증서·강의계획서·연구실적서·규정). `pdf-embedding-init` 이 읽기 전용으로 마운트해 `s3://pdf/seed/` 로 올림 |

PDF 파싱·임베딩·적재는 [services/pdf-embedding](../pdf-embedding/README.md) Worker 가 합니다.

## 1. 컬렉션

| 컬렉션 | 만드는 쪽 | 벡터 | 본문 필드 |
| --- | --- | --- | --- |
| `documents` | `pdf-embedding-worker` | named `dense` (bge-m3, 1024, Cosine). `sparse` 슬롯은 비어 있음 | `content` (표는 Markdown) |

LangGraph 에이전트(`apps/chat/backend/datasources/vector.ts`)가 이 컬렉션을 검색합니다. payload 에 업무 메타데이터가 없어서, 파일명(`file_name`)으로 RDB `public.documents` 와 맞춰 `doc_id`·`doc_type`·`owner_id` 를 붙입니다.

```bash
curl -s localhost:6333/collections | jq
curl -s localhost:6333/collections/documents | jq '.result.points_count'
```

대시보드: <http://localhost:6333/dashboard>

## 2. 데이터 저장 위치 · 초기화

Qdrant 데이터는 Docker 볼륨이 아니라 이 디렉터리의 `qdrant_storage/` (bind mount, git 제외)에 저장됩니다. `docker compose down -v` 로는 지워지지 않아서 `make reset` 이 이 폴더도 함께 지웁니다.

Point 는 `pdf.documents.id`(무작위 UUID)로 만들어지므로, consumer DB 와 Qdrant 는 같이 초기화해야 옛 Point 가 남지 않습니다. `make reset` 을 쓰면 둘 다 지워지고 Worker 가 `documents` 를 다시 채웁니다.

반대로 `pdf.documents` 는 그대로 두고 Qdrant 만 지웠다면 Worker 가 재처리할 이유가 없어 컬렉션이 비어 있게 됩니다. 이때는 Airflow 에서 `pdf_embedding_pipeline` 을 `reprocess=reindex_all` 로 실행하세요.
