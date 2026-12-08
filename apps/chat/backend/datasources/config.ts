// 데이터소스 접속 정보. 기본값은 루트 compose.yaml 로 띄운 로컬 컨테이너 기준이다.
const env = (key: string, fallback: string) => process.env[key] ?? fallback;

export const config = {
  // postgres_consumer (CDC 로 복제된 업무 데이터 public.*, PDF 파이프라인 메타데이터 pdf.*)
  postgresUrl: env(
    "CONSUMER_DATABASE_URL",
    "postgresql://admin:password123@localhost:5433/consumer",
  ),

  // ontology (Neo4j)
  neo4jUri: env("NEO4J_URI", "bolt://localhost:7687"),
  neo4jUser: env("NEO4J_USER", "neo4j"),
  neo4jPassword: env("NEO4J_PASSWORD", "password123"),

  // qdrant (pdf-embedding-worker 가 적재한 컬렉션)
  qdrantUrl: env("QDRANT_URL", "http://localhost:6333"),
  qdrantCollection: env("QDRANT_COLLECTION", "documents"),
  qdrantVectorName: "dense",
  // services/qdrant 실습에서 적재한 참고 컬렉션 (doc_id / doc_type / owner_id payload 포함)
  qdrantRefCollection: env("QDRANT_REF_COLLECTION", "pdf_documents"),
  embeddingVersion: env("EMBEDDING_VERSION", "1"),

  // iceberg (Trino 로 조회)
  trinoUrl: env("TRINO_URL", "http://localhost:8081"),
  trinoUser: env("TRINO_USER", "ax-chat"),

  // ollama: 질의 임베딩은 파이프라인과 같은 bge-m3 를 써야 벡터 공간이 맞는다
  ollamaUrl: env("OLLAMA_BASE_URL", "http://localhost:11434"),
  embeddingModel: env("EMBEDDING_MODEL", "bge-m3"),
  // 설치된 qwen3:4b 는 Thinking 전용 파인튜닝이라 추론을 끌 수 없어 답변 1개에 1~2분 걸린다.
  // 조회 결과로 답을 쓰는 일에는 비추론 모델이 빠르고 정확하다 (qwen2.5:3b 약 3~5초).
  chatModel: env("CHAT_MODEL", "qwen2.5:3b"),
  synthModel: env("SYNTH_MODEL", "qwen2.5:3b"),

  // 날짜 계산 기준일 (근속 기간, "이번 학기"). 비우면 오늘. 데모 데이터 기준일은 2026-12-08
  asOfDate: process.env.AS_OF_DATE as string | undefined,
};
