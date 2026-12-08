# PDF RAG with Qdrant

PDF 문서를 분석하고 벡터 데이터베이스에 저장한 뒤, 자연어 질문을 통해 관련 문서를 검색하고 LLM이 답변하는 **RAG(Retrieval-Augmented Generation) 시스템 컨셉 프로젝트**입니다.

Docling을 이용해 PDF의 문서 구조와 내용을 추출하고, HybridChunker로 문서를 적절한 크기로 분할합니다. 이후 BGE-M3 임베딩 모델로 벡터화하여 Qdrant에 저장하고, 사용자의 질문과 유사한 문서 조각을 검색해 Qwen3가 답변을 생성합니다.

## 1. 프로젝트 개요

### 구현 목적

일반적인 LLM은 학습하지 않은 사내 문서나 최신 PDF 자료에 대한 정보를 알지 못합니다.

이 프로젝트는 외부 문서를 LLM에 연결하는 RAG 구조를 구현하여 다음 과정을 확인하는 것을 목표로 합니다.

- PDF 문서에서 텍스트와 구조 추출
- 문서 내용을 의미 있는 단위로 분할(Chunking)
- 텍스트를 벡터로 변환(Embedding)
- 벡터 데이터베이스에 문서 저장
- 사용자 질문과 유사한 문서 검색(Retrieval)
- 검색된 문서를 기반으로 LLM 답변 생성(Generation)

### 전체 데이터 흐름

```text
                  [ PDF 문서 ]
                       |
                       v
              +------------------+
              |     Docling      |
              | PDF 구조 및 내용 추출 |
              +------------------+
                       |
                       v
              +------------------+
              |   HybridChunker  |
              | 문서 분할 및 정리  |
              +------------------+
                       |
                       v
              +------------------+
              |     BGE-M3       |
              |    Embedding     |
              +------------------+
                       |
                       v
              +------------------+
              |      Qdrant      |
              |   Vector Store   |
              +------------------+


 [ 사용자 질문 ]
        |
        v
 +------------------+
 |     BGE-M3       |
 | 질문 벡터화      |
 +------------------+
        |
        v
 +------------------+
 |      Qdrant      |
 | 유사 문서 검색   |
 +------------------+
        |
        v
 +------------------+
 | 검색된 문서 내용 |
 +------------------+
        |
        v
 +------------------+
 |     Qwen3        |
 |   LLM 답변 생성  |
 +------------------+
        |
        v
 [ 최종 답변 ]
```

## 2. 기술 스택

| 구분             | 기술           | 역할                                |
| ---------------- | -------------- | ----------------------------------- |
| Document Parsing | Docling        | PDF 문서 구조 및 내용 추출          |
| Chunking         | HybridChunker  | 문서 구조와 토큰 길이를 고려한 분할 |
| Embedding        | BGE-M3         | 텍스트를 벡터로 변환                |
| Vector Database  | Qdrant         | 문서 벡터 저장 및 유사도 검색       |
| LLM              | Qwen3 4B       | 검색 결과를 기반으로 답변 생성      |
| Model Runtime    | Ollama         | 로컬 AI 모델 실행                   |
| Application      | Python         | 문서 처리 및 RAG 파이프라인 구현    |
| Infrastructure   | Docker Compose | Qdrant 실행 및 관리                 |

## 3. 프로젝트 구조

```text
qdrant-rag/
├── data/
│   ├── pdf/                  # 원본 PDF 문서
│   └── *.md                  # PDF 변환 결과
│
├── qdrant_storage/           # Qdrant 데이터 저장소
│
├── scripts/
│   ├── parse_pdf.py          # PDF → Markdown 변환
│   └── inspect_chunks.py     # Chunk 분할 결과 확인
│
├── src/
│   ├── config.py             # 환경 설정
│   ├── embedding.py           # BGE-M3 임베딩
│   ├── ingestion.py           # 문서 벡터화 및 Qdrant 저장
│   ├── retrieval.py           # 유사 문서 검색
│   └── generation.py          # LLM 답변 생성
│
├── docker-compose.yml
├── requirements.txt
├── .env
└── .gitignore
```

## 4. 실행 방법

### 4.1. 사전 요구 사항

- Python
- Docker Desktop
- Ollama

### 4.2. Qdrant 실행

Docker Compose로 Qdrant를 실행합니다.

```bash
docker compose up -d
```

실행 상태 확인:

```bash
docker compose ps
```

Qdrant Dashboard:

http://localhost:6333/dashboard

### 4.3. Ollama 모델 준비

임베딩 모델과 LLM을 다운로드합니다.

```bash
ollama pull bge-m3
ollama pull qwen3:4b
```

모델 실행 확인:

```bash
ollama run qwen3:4b
```

### 4.4. Python 환경 구성

```bash
python -m venv .venv
source .venv/bin/activate
```

필요한 패키지를 설치합니다.

```bash
pip install -r requirements.txt
```

### 4.5. PDF 문서 준비

`data/pdf/` 디렉터리에 분석할 PDF 파일을 넣습니다.

```text
data/
└── pdf/
    ├── company_guide.pdf
    └── technical_document.pdf
```

### 4.6. [테스트] PDF 문서 변환

```
주의:
테스트 파일명이 하드코딩이라 반드시 company_guide.pdf 이여야 합니다. 테스트가 아닌 최종 실행은 *.pdf 대상으로 하니 괜찮습니다.
```

Docling으로 PDF를 Markdown으로 변환합니다.

```bash
python scripts/parse_pdf.py
```

변환 결과는 `data/` 디렉터리에서 확인할 수 있습니다.

### 4.7. [테스트] Chunk 분할 결과 확인

위에서 테스트로 가공된 PDF 문서를 HybridChunker로 분할한 결과를 확인합니다.

```bash
python scripts/inspect_chunks.py
```

문서가 어떤 단위로 분할되는지, 각 Chunk에 어떤 내용이 포함되는지 확인할 수 있습니다.

### 4.8. RAG 파이프라인 실행

문서 적재 및 질문 처리는 다음 모듈을 사용합니다.

| 모듈                | 역할                                  |
| ------------------- | ------------------------------------- |
| `src/ingestion.py`  | 문서 Chunk를 임베딩하여 Qdrant에 저장 |
| `src/retrieval.py`  | 질문과 유사한 문서 Chunk 검색         |
| `src/generation.py` | 검색 결과를 활용해 Qwen3 답변 생성    |

실제 실행 명령은 각 모듈에 정의된 실행 진입점에 따릅니다.

```bash
# Qdrant 데이터 적재: data/pdf/ 내 PDF 문서를 분석하여 Qdrant에 저장
python -m src.ingestion
# RAG 답변 테스트: LLM 질문하듯이 물어보면 RAG 답변 옵니다.
python -m src.generation
```

## 5. 실행 결과 확인

### 5.1. Qdrant Dashboard

브라우저에서 다음 주소로 접속합니다.

http://localhost:6333/dashboard

Qdrant에 저장된 Collection과 Vector 정보를 확인할 수 있습니다.

기본 Collection 이름:

```text
pdf_documents
```

### 5.2. REST API로 저장 데이터 확인

Qdrant는 REST API를 제공합니다.

**① Collection 목록 조회**

```bash
curl http://localhost:6333/collections
```

**② Collection 상세 정보 조회**

```bash
curl http://localhost:6333/collections/pdf_documents
```

**③ 저장된 문서 Chunk 조회**

```bash
curl -X POST \
  http://localhost:6333/collections/pdf_documents/points/scroll \
  -H "Content-Type: application/json" \
  -d '{
    "limit": 5,
    "with_payload": true,
    "with_vector": false
  }'
```

저장된 데이터의 Payload에서 다음 정보를 확인할 수 있습니다.

| 필드           | 설명                 |
| -------------- | -------------------- |
| `document_id`  | 원본 문서 식별자     |
| `source`       | 원본 PDF 파일명      |
| `page_numbers` | 원본 PDF 페이지 정보 |
| `chunk_index`  | 문서 내 Chunk 순서   |
| `text`         | 추출된 문서 내용     |

### 5.3. RAG 동작 확인

RAG의 핵심 동작은 다음과 같습니다.

```text
질문:
"회사 연차 사용 규정은 어떻게 돼?"

        |
        v

[ BGE-M3 ]
질문을 벡터로 변환

        |
        v

[ Qdrant ]
질문과 유사한 문서 Chunk 검색

        |
        v

[ Retrieved Context ]
연차 관련 문서 내용 추출

        |
        v

[ Qwen3 ]
검색된 문서 내용을 참고하여 답변 생성

        |
        v

답변:
"연차는 관련 규정에 따라 사용할 수 있으며..."
```

※ 위 내용은 동작 개념을 설명하기 위한 예시입니다. 실제 답변은 적재한 PDF 문서의 내용에 따라 달라집니다.

## 6. 핵심 학습 포인트

이 프로젝트에서 중점적으로 확인할 내용입니다.

| 구분             | 학습 내용                                        |
| ---------------- | ------------------------------------------------ |
| Document Parsing | PDF의 텍스트, 표, 제목 및 문서 구조 추출         |
| Chunking         | Chunk 크기와 분할 기준이 검색 품질에 미치는 영향 |
| Embedding        | 텍스트를 벡터로 변환하는 원리                    |
| Vector Database  | 벡터 저장, Cosine 유사도 검색                    |
| Retrieval        | 사용자 질문과 관련된 문서 검색                   |
| Generation       | 검색된 문서를 기반으로 LLM 답변 생성             |
| Metadata         | 문서 출처와 페이지 정보 관리                     |
| RAG Quality      | 검색 정확도와 답변 품질 개선                     |

## 7. 향후 확장 계획

- 여러 PDF 문서 동시 적재
- 문서 변경 및 삭제 처리
- Metadata 기반 검색 필터링
- Dense + Sparse Hybrid Search
- Reranking을 통한 검색 정확도 개선
- OCR을 활용한 이미지 기반 PDF 처리
- RAG 평가 및 검색 품질 측정
- Apache Airflow를 통한 문서 적재 자동화
- SeaweedFS를 활용한 원본 PDF 저장
- PostgreSQL을 활용한 문서 메타데이터 및 처리 상태 관리

## 8. 프로젝트에서 확인할 수 있는 것

이 프로젝트를 실행하면 다음과 같은 RAG의 기본 동작을 직접 확인할 수 있습니다.

1. PDF 문서가 Markdown 및 Chunk로 변환되는 과정
2. 문서 Chunk가 임베딩 벡터로 변환되는 과정
3. Qdrant에 벡터와 원본 문서 정보가 저장되는 과정
4. 자연어 질문으로 관련 문서 Chunk를 검색하는 과정
5. 검색된 문서 내용을 기반으로 LLM이 답변을 생성하는 과정

**최종 목표는 PDF 기반 RAG 파이프라인을 직접 구현하고, 문서 검색부터 LLM 답변 생성까지의 전체 흐름을 이해하는 것입니다.**
