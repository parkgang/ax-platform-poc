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
  chatModel: env("CHAT_MODEL", "qwen3:4b"),
};
