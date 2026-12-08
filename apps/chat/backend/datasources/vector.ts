// 벡터 DB: Qdrant (공식 @qdrant/js-client-rest) + Ollama bge-m3 질의 임베딩
//
// 두 컬렉션을 함께 검색한다. 둘 다 bge-m3(Ollama /api/embed)로 임베딩되어 같은 질의 벡터를 쓸 수 있다.
//
// | 컬렉션          | 적재 주체                          | 벡터             | 본문 필드 | 업무 메타데이터            |
// | documents       | pdf-embedding-worker (46개 문서)   | named "dense"    | content   | 없음 → RDB 로 보강         |
// | pdf_documents   | services/qdrant 실습 (26개 문서)   | unnamed(기본)    | text      | doc_id/doc_type/owner_id   |
//
// 결과에는 두 컬렉션 모두 RDB public.documents 기준의 doc_id / doc_type / owner_id 를 붙여 같은 모양으로 돌려준다.
import { QdrantClient } from "@qdrant/js-client-rest";

import { config } from "./config";
import { sql } from "./rdb";

let client: QdrantClient | undefined;

function getClient() {
  client ??= new QdrantClient({
    url: config.qdrantUrl,
    checkCompatibility: false,
  });
  return client;
}

export type DocChunk = {
  collection: string;
  score?: number;
  fileName: string;
  docId?: string;
  docType?: string;
  ownerId?: string;
  title?: string;
  chunkIndex: number;
  pages: number[];
  headings: string[];
  content: string;
};

/** 문서 필터. 여러 조건을 주면 AND 로 묶는다. */
export type DocFilter = {
  docIds?: string[];
  docTypes?: string[];
  ownerIds?: string[];
  fileNames?: string[];
};

// 컬렉션에서 읽은 그대로의 청크 (업무 메타데이터는 withMeta 에서 붙인다)
type RawChunk = Omit<
  DocChunk,
  "collection" | "docId" | "docType" | "ownerId" | "title"
>;

type Payload = Record<string, unknown>;
type Point = { score?: number; payload?: Payload | null };

type CollectionSpec = {
  name: string;
  /** named vector 이름. 기본(unnamed) 벡터면 undefined */
  using?: string;
  payloadFields: string[];
  /** 대상 파일명 → Qdrant 필터 조건 */
  filter: (fileNames: string[]) => Promise<Record<string, unknown>[]>;
  toChunk: (point: Point) => RawChunk;
};

const COLLECTIONS: CollectionSpec[] = [
  {
    name: config.qdrantCollection,
    using: config.qdrantVectorName,
    payloadFields: [
      "file_name",
      "chunk_index",
      "page_numbers",
      "headings",
      "content",
    ],
    // 이전 실행에서 남은 Point(다른 document_id)가 섞여 있어서
    // 작업 DB(pdf.documents)에서 SUCCESS 인 문서의 document_id 로만 찾는다.
    filter: async (fileNames) => [
      {
        key: "document_id",
        match: { any: await activeDocumentIds(fileNames) },
      },
      { key: "embedding_version", match: { value: config.embeddingVersion } },
    ],
    toChunk: (point) => {
      const p = point.payload ?? {};
      return {
        score: point.score,
        fileName: String(p.file_name ?? ""),
        chunkIndex: Number(p.chunk_index ?? 0),
        pages: (p.page_numbers as number[] | undefined) ?? [],
        headings: (p.headings as string[] | undefined) ?? [],
        content: String(p.content ?? ""),
      };
    },
  },
  {
    name: config.qdrantRefCollection,
    payloadFields: ["source", "chunk_index", "page_numbers", "text"],
    filter: async (fileNames) => [{ key: "source", match: { any: fileNames } }],
    toChunk: (point) => {
      const p = point.payload ?? {};
      return {
        score: point.score,
        fileName: String(p.source ?? ""),
        chunkIndex: Number(p.chunk_index ?? 0),
        pages: (p.page_numbers as number[] | undefined) ?? [],
        headings: [],
        content: String(p.text ?? ""),
      };
    },
  },
];

/** 파이프라인(embedding_service.OllamaEmbedder)과 같은 방식으로 질의를 임베딩한다. */
export async function embed(text: string): Promise<number[]> {
  const response = await fetch(`${config.ollamaUrl}/api/embed`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ model: config.embeddingModel, input: [text] }),
  });
  if (!response.ok) {
    throw new Error(
      `Ollama 임베딩 실패: ${response.status} ${await response.text()}`,
    );
  }
  const body = (await response.json()) as { embeddings: number[][] };
  return body.embeddings[0];
}

async function activeDocumentIds(fileNames: string[]): Promise<string[]> {
  const rows = await sql<{ id: string }>(
    `SELECT id::text AS id FROM pdf.documents
      WHERE status = 'SUCCESS' AND file_name = ANY($1::text[])`,
    [fileNames],
  );
  return rows.map((row) => row.id);
}

// ---------------------------------------------------------------------------
// 업무 메타데이터: RDB public.documents (46개 문서 전체) 를 기준으로 한다
// ---------------------------------------------------------------------------

type DocMeta = Pick<
  DocChunk,
  "fileName" | "docId" | "docType" | "ownerId" | "title"
>;

/** 필터에 맞는 문서 목록. file_path('pdf/x.pdf') 의 파일명이 Qdrant 의 file_name / source 와 같다. */
async function resolveDocs(filter: DocFilter): Promise<DocMeta[]> {
  return sql<DocMeta>(
    `SELECT regexp_replace(file_path, '^.*/', '') AS "fileName",
            doc_id AS "docId", doc_type AS "docType",
            owner_id AS "ownerId", title
       FROM documents
      WHERE ($1::text[] IS NULL OR doc_id   = ANY($1::text[]))
        AND ($2::text[] IS NULL OR doc_type = ANY($2::text[]))
        AND ($3::text[] IS NULL OR owner_id = ANY($3::text[]))
        AND ($4::text[] IS NULL OR regexp_replace(file_path, '^.*/', '') = ANY($4::text[]))`,
    [
      filter.docIds ?? null,
      filter.docTypes ?? null,
      filter.ownerIds ?? null,
      filter.fileNames ?? null,
    ],
  );
}

function withMeta(
  collection: string,
  chunk: RawChunk,
  metaByFile: Map<string, DocMeta>,
): DocChunk {
  return { collection, ...chunk, ...metaByFile.get(chunk.fileName) };
}

// ---------------------------------------------------------------------------
// 검색 / 전체 조회
// ---------------------------------------------------------------------------

/** 의미 검색 (top-k). 두 컬렉션을 같이 찾아 점수순으로 합친다. */
export async function searchDocs(
  query: string,
  { limit = 5, ...filter }: DocFilter & { limit?: number } = {},
): Promise<DocChunk[]> {
  const [vector, docs] = await Promise.all([embed(query), resolveDocs(filter)]);
  if (docs.length === 0) return [];
  const fileNames = docs.map((d) => d.fileName);
  const metaByFile = new Map(docs.map((d) => [d.fileName, d]));

  const perCollection = await Promise.all(
    COLLECTIONS.map(async (spec) => {
      const result = await getClient().query(spec.name, {
        query: vector,
        using: spec.using,
        // 컬렉션 간 중복을 걸러낸 뒤에도 limit 개가 남도록 넉넉히 가져온다
        limit: limit * 2,
        with_payload: spec.payloadFields,
        filter: { must: await spec.filter(fileNames) },
      });
      return result.points.map((point) =>
        withMeta(spec.name, spec.toChunk(point), metaByFile),
      );
    }),
  );

  // 같은 bge-m3 cosine 점수라 그대로 비교해서 합친다.
  // 같은 문서의 같은 본문이 두 컬렉션에 모두 있으면 (점수도 같다) 하나만 남긴다.
  const seen = new Set<string>();
  return perCollection
    .flat()
    .sort((a, b) => (b.score ?? 0) - (a.score ?? 0))
    .filter((chunk) => {
      const key = `${chunk.fileName}\u0000${chunk.content.replace(/\s+/g, " ").trim()}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .slice(0, limit);
}

/**
 * 필터에 맞는 청크를 전부 가져온다 (집계용, top-k 검색 아님).
 * 같은 문서가 두 컬렉션에 모두 있을 수 있으므로, 금액 합산 등에서는 문서(docId)당 한 컬렉션만 써야 한다.
 */
export async function scrollDocs(filter: DocFilter): Promise<DocChunk[]> {
  const docs = await resolveDocs(filter);
  if (docs.length === 0) return [];
  const fileNames = docs.map((d) => d.fileName);
  const metaByFile = new Map(docs.map((d) => [d.fileName, d]));

  const chunks: DocChunk[] = [];
  for (const spec of COLLECTIONS) {
    const must = await spec.filter(fileNames);
    let offset: string | number | undefined | null = undefined;
    do {
      const page: Awaited<ReturnType<QdrantClient["scroll"]>> =
        await getClient().scroll(spec.name, {
          limit: 100,
          offset: offset ?? undefined,
          with_payload: spec.payloadFields,
          filter: { must },
        });
      chunks.push(
        ...page.points.map((point) =>
          withMeta(spec.name, spec.toChunk(point), metaByFile),
        ),
      );
      offset = page.next_page_offset as string | number | null | undefined;
    } while (offset);
  }

  return chunks.sort(
    (a, b) =>
      a.fileName.localeCompare(b.fileName) ||
      a.collection.localeCompare(b.collection) ||
      a.chunkIndex - b.chunkIndex,
  );
}
