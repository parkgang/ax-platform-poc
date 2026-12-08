import {
  Annotation,
  END,
  MessagesAnnotation,
  START,
  StateGraph,
} from "@langchain/langgraph";

import { AIMessage } from "@langchain/core/messages";
import { ChatOllama } from "@langchain/ollama";

import { config } from "./datasources/config";
import { cypher } from "./datasources/graph";
import { literal, trinoQuery } from "./datasources/lake";
import { sql } from "./datasources/rdb";
import { searchDocs } from "./datasources/vector";

// Ollama LLM (일반 대화에만 사용)
const model = new ChatOllama({
  model: config.chatModel,
  baseUrl: config.ollamaUrl,
});

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

type Route = "graph" | "rdb" | "vector" | "lake" | "chat";

type Entity = { label: string; id: string; name: string };

const AgentState = Annotation.Root({
  ...MessagesAnnotation.spec,
  // router 가 정한 경로와 질문에서 찾은 엔티티
  route: Annotation<Route>,
  question: Annotation<string>,
  entities: Annotation<Entity[]>,
});

type State = typeof AgentState.State;

// ---------------------------------------------------------------------------
// 엔티티 사전: 온톨로지의 (id, name) 을 질문 문자열과 매칭한다
// ---------------------------------------------------------------------------

let entityCache: { at: number; entities: Entity[] } | undefined;

async function loadEntities(): Promise<Entity[]> {
  if (entityCache && Date.now() - entityCache.at < 5 * 60_000) {
    return entityCache.entities;
  }
  // id 가 없는 노드는 예전 직무/기술 실습 데이터라 제외한다
  const entities = await cypher<Entity>(
    `MATCH (n)
      WHERE n.id IS NOT NULL AND n.name IS NOT NULL
        AND NOT n:Document AND NOT n:Offering
     RETURN labels(n)[0] AS label, n.id AS id, n.name AS name`,
  );
  // 긴 이름부터 매칭해야 '인공지능' 이 '인공지능 반도체' 안에서 먼저 잡히지 않는다
  entities.sort((a, b) => b.name.length - a.name.length);
  entityCache = { at: Date.now(), entities };
  return entities;
}

function findEntities(question: string, entities: Entity[]): Entity[] {
  // 1) 긴 이름부터 질문에서 지워 가며 매칭된 이름/ID 를 모은다
  const names = new Set<string>();
  const ids = new Set<string>();
  let rest = question;
  for (const entity of entities) {
    if (rest.includes(entity.id)) {
      ids.add(entity.id);
      rest = rest.replaceAll(entity.id, " ");
    }
    if (names.has(entity.name) || rest.includes(entity.name)) {
      names.add(entity.name);
      rest = rest.replaceAll(entity.name, " ");
    }
  }
  // 2) 같은 이름의 엔티티는 모두 돌려준다 (동명이인 판단은 다음 노드의 몫)
  return entities.filter((e) => ids.has(e.id) || names.has(e.name));
}

// ---------------------------------------------------------------------------
// 1. Router
// ---------------------------------------------------------------------------

// 테스트용 명시 경로: "/graph 홍길동" 처럼 쓰면 해당 저장소로 바로 보낸다
const PREFIX_ROUTES: Record<string, Route> = {
  "/graph": "graph",
  "/sql": "rdb",
  "/doc": "vector",
  "/lake": "lake",
  "/chat": "chat",
};

const KEYWORDS = {
  // Iceberg: 변경 이력/원천 보관
  lake: /이력|히스토리|변경\s*내역|스냅샷|원본\s*청크/,
  // 온톨로지: 엔티티 사이의 관계를 따라가야 하는 질문
  graph:
    /지도\s*교수|공동\s*연구|연구\s*(분야|하는)|들었던|수강|가르치|강의하는|선수\s*과목|거주|관계|연결/,
  // PDF: 규정·학칙·문서 내용
  vector:
    /규정|학칙|조항|제\s*\d+\s*조|기준|최대|최소|몇\s*(년|학점|회)|방법|절차|영수증|강의계획서|평가/,
};

async function routerNode(state: State): Promise<Partial<State>> {
  const lastMessage = state.messages.at(-1);
  let question =
    typeof lastMessage?.content === "string" ? lastMessage.content.trim() : "";

  let route: Route | undefined;
  const prefix = question.split(/\s+/, 1)[0];
  if (prefix in PREFIX_ROUTES) {
    route = PREFIX_ROUTES[prefix];
    question = question.slice(prefix.length).trim();
  }

  const entities = findEntities(question, await loadEntities());

  if (!route) {
    if (KEYWORDS.lake.test(question)) route = "lake";
    else if (entities.length > 0 && KEYWORDS.graph.test(question))
      route = "graph";
    else if (KEYWORDS.vector.test(question)) route = "vector";
    else if (entities.length > 0) route = "rdb";
    else route = "chat";
  }

  return { route, question, entities };
}

function routeCondition(state: State): Route {
  return state.route;
}

// ---------------------------------------------------------------------------
// 2. 온톨로지 (Neo4j): 엔티티의 1-hop 관계
// ---------------------------------------------------------------------------

async function graphNode(state: State): Promise<Partial<State>> {
  if (state.entities.length === 0) {
    return reply("graph", "질문에서 온톨로지 엔티티를 찾지 못했습니다.");
  }

  const sections: string[] = [];
  for (const entity of state.entities) {
    const rows = await cypher<{
      rel: string;
      outgoing: boolean;
      label: string;
      id: string;
      name: string;
      props: Record<string, unknown>;
    }>(
      `MATCH (n {id: $id})-[r]-(m)
        WHERE m.id IS NOT NULL
       RETURN type(r) AS rel, startNode(r) = n AS outgoing,
              labels(m)[0] AS label, m.id AS id, m.name AS name,
              properties(r) AS props
       ORDER BY rel, id
       LIMIT 40`,
      { id: entity.id },
    );
    const lines = rows.map((row) => {
      const arrow = row.outgoing ? `-[${row.rel}]->` : `<-[${row.rel}]-`;
      const { source, ...rest } = row.props;
      const extra = Object.keys(rest).length ? ` ${JSON.stringify(rest)}` : "";
      return `- ${arrow} (${row.label} ${row.id} ${row.name})${extra} · source=${source ?? "-"}`;
    });
    sections.push(
      `**${entity.label} ${entity.id} ${entity.name}**\n${lines.join("\n") || "- 관계 없음"}`,
    );
  }
  return reply("graph", sections.join("\n\n"));
}

// ---------------------------------------------------------------------------
// 3. RDB (postgres_consumer): 엔티티의 기본 정보
// ---------------------------------------------------------------------------

async function rdbNode(state: State): Promise<Partial<State>> {
  const ids = (label: string) =>
    state.entities.filter((e) => e.label === label).map((e) => e.id);

  const sections: string[] = [];

  const students = ids("Student");
  if (students.length) {
    const rows = await sql(
      `SELECT s.student_id, s.name, d.name AS dept, p.name AS advisor,
              s.admission_year, s.status
         FROM students s
         LEFT JOIN departments d ON d.dept_id = s.dept_id
         LEFT JOIN professors p ON p.prof_id = s.advisor_prof_id
        WHERE s.student_id = ANY($1)
        ORDER BY s.student_id`,
      [students],
    );
    sections.push(table("students", rows));
  }

  const professors = ids("Professor");
  if (professors.length) {
    const rows = await sql(
      `SELECT p.prof_id, p.name, d.name AS dept, p.position,
              p.hire_date, p.retire_date
         FROM professors p
         LEFT JOIN departments d ON d.dept_id = p.dept_id
        WHERE p.prof_id = ANY($1)
        ORDER BY p.prof_id`,
      [professors],
    );
    sections.push(table("professors", rows));
  }

  const courses = ids("Course");
  if (courses.length) {
    const rows = await sql(
      `SELECT c.course_id, c.name, d.name AS dept, c.credits,
              c.prereq_course_id
         FROM courses c
         LEFT JOIN departments d ON d.dept_id = c.dept_id
        WHERE c.course_id = ANY($1)
        ORDER BY c.course_id`,
      [courses],
    );
    sections.push(table("courses", rows));
  }

  return reply(
    "rdb",
    sections.join("\n\n") ||
      `RDB 조회 대상(학생·교수·과목)을 찾지 못했습니다. 찾은 엔티티: ${describe(state.entities)}`,
  );
}

// ---------------------------------------------------------------------------
// 4. 벡터 DB (Qdrant): PDF 의미 검색
// ---------------------------------------------------------------------------

async function vectorNode(state: State): Promise<Partial<State>> {
  // documents + pdf_documents 두 컬렉션을 함께 검색한다
  const hits = await searchDocs(state.question, { limit: 5 });
  if (hits.length === 0) return reply("vector", "관련 문서를 찾지 못했습니다.");

  const body = hits
    .map(
      (hit, i) =>
        `${i + 1}. **${hit.title ?? hit.fileName}** ` +
        `(${hit.docId ?? "-"} · ${hit.docType ?? "-"} · owner ${hit.ownerId ?? "-"} · ` +
        `p.${hit.pages.join(",") || "-"} · ${hit.collection} · score ${hit.score?.toFixed(3)})\n` +
        hit.content
          .split("\n")
          .map((line) => `   > ${line}`)
          .join("\n"),
    )
    .join("\n\n");
  return reply("vector", body);
}

// ---------------------------------------------------------------------------
// 5. Iceberg (Trino): CDC 로 쌓인 변경 이력
// ---------------------------------------------------------------------------

async function lakeNode(state: State): Promise<Partial<State>> {
  const sections: string[] = [];

  const students = state.entities.filter((e) => e.label === "Student");
  if (students.length) {
    const rows = await trinoQuery(
      `SELECT student_id, name, dept_id, status, __op AS op,
              CAST(from_unixtime(__source_ts_ns / 1e9) AS varchar) AS changed_at
         FROM iceberg.cdc.cdc_public_students
        WHERE student_id IN (${students.map((s) => literal(s.id)).join(", ")})
        ORDER BY student_id, __source_ts_ns`,
    );
    sections.push(table("iceberg.cdc.cdc_public_students", rows));
  }

  const professors = state.entities.filter((e) => e.label === "Professor");
  if (professors.length) {
    const rows = await trinoQuery(
      `SELECT prof_id, name, position, CAST(retire_date AS varchar) AS retire_date,
              __op AS op,
              CAST(from_unixtime(__source_ts_ns / 1e9) AS varchar) AS changed_at
         FROM iceberg.cdc.cdc_public_professors
        WHERE prof_id IN (${professors.map((p) => literal(p.id)).join(", ")})
        ORDER BY prof_id, __source_ts_ns`,
    );
    sections.push(table("iceberg.cdc.cdc_public_professors", rows));
  }

  if (sections.length === 0) {
    // 엔티티가 없으면 PDF 청크 원본 보관 현황을 보여준다
    const rows = await trinoQuery(
      `SELECT split_part(file_name, '_', 1) AS kind,
              count(DISTINCT file_name) AS files, count(*) AS chunks
         FROM iceberg.pdf.document_chunks
        GROUP BY 1 ORDER BY 1`,
    );
    sections.push(table("iceberg.pdf.document_chunks", rows));
  }

  return reply("lake", sections.join("\n\n"));
}

// ---------------------------------------------------------------------------
// 6. 일반 질문
// ---------------------------------------------------------------------------

async function chatNode(state: State): Promise<Partial<State>> {
  const response = await model.invoke([
    {
      role: "system",
      content: "너는 친절한 AI 개발 도우미야. 한국어로 답변해.",
    },
    ...state.messages,
  ]);

  return {
    messages: [response],
  };
}

// ---------------------------------------------------------------------------
// helpers
// ---------------------------------------------------------------------------

function reply(route: Route, body: string): Partial<State> {
  return { messages: [new AIMessage(`\`[route: ${route}]\`\n\n${body}`)] };
}

function describe(entities: Entity[]) {
  return (
    entities.map((e) => `${e.label} ${e.id} ${e.name}`).join(", ") || "없음"
  );
}

function table(title: string, rows: Record<string, unknown>[]) {
  if (rows.length === 0) return `**${title}**: 결과 없음`;
  const cols = Object.keys(rows[0]);
  const cell = (v: unknown) =>
    v === null || v === undefined ? "-" : String(v);
  return [
    `**${title}**`,
    `| ${cols.join(" | ")} |`,
    `| ${cols.map(() => "---").join(" | ")} |`,
    ...rows.map((row) => `| ${cols.map((c) => cell(row[c])).join(" | ")} |`),
  ].join("\n");
}

// ---------------------------------------------------------------------------
// Graph 구성
// ---------------------------------------------------------------------------

const graph = new StateGraph(AgentState)
  .addNode("router", routerNode)
  .addNode("graph", graphNode)
  .addNode("rdb", rdbNode)
  .addNode("vector", vectorNode)
  .addNode("lake", lakeNode)
  .addNode("chat", chatNode)

  .addEdge(START, "router")

  .addConditionalEdges("router", routeCondition, {
    graph: "graph",
    rdb: "rdb",
    vector: "vector",
    lake: "lake",
    chat: "chat",
  })

  .addEdge("graph", END)
  .addEdge("rdb", END)
  .addEdge("vector", END)
  .addEdge("lake", END)
  .addEdge("chat", END)

  .compile();

export default graph;
