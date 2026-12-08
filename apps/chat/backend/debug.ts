// 저장소 단독 조회 (테스트용): "/graph 홍길동", "/sql 운영체제", "/doc 휴학", "/lake"
// router 판단을 건너뛰고 해당 저장소 결과를 LLM 없이 그대로 보여준다.
import { cypher } from "./datasources/graph";
import { literal, trinoQuery } from "./datasources/lake";
import { sql } from "./datasources/rdb";
import { searchDocs } from "./datasources/vector";
import type { Entity } from "./lib/entities";

export type DebugRoute = "graph" | "rdb" | "vector" | "lake";

export const DEBUG_PREFIXES: Record<string, DebugRoute | "chat"> = {
  "/graph": "graph",
  "/sql": "rdb",
  "/doc": "vector",
  "/lake": "lake",
  "/chat": "chat",
};

export async function runDebug(
  route: DebugRoute,
  question: string,
  entities: Entity[],
): Promise<string> {
  switch (route) {
    case "graph":
      return graphNeighborhood(entities);
    case "rdb":
      return rdbProfile(entities);
    case "vector":
      return vectorSearch(question);
    case "lake":
      return lakeHistory(entities);
  }
}

// 온톨로지: 엔티티의 1-hop 관계
async function graphNeighborhood(entities: Entity[]) {
  if (entities.length === 0)
    return "질문에서 온톨로지 엔티티를 찾지 못했습니다.";
  const sections: string[] = [];
  for (const entity of entities) {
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
  return sections.join("\n\n");
}

// RDB: 학생·교수·과목 기본 정보
async function rdbProfile(entities: Entity[]) {
  const ids = (label: string) =>
    entities.filter((e) => e.label === label).map((e) => e.id);
  const sections: string[] = [];

  const students = ids("Student");
  if (students.length) {
    const rows = await sql(
      `SELECT s.student_id, s.name, d.name AS dept, p.name AS advisor,
              s.admission_year, s.status
         FROM students s
         LEFT JOIN departments d ON d.dept_id = s.dept_id
         LEFT JOIN professors p ON p.prof_id = s.advisor_prof_id
        WHERE s.student_id = ANY($1) ORDER BY s.student_id`,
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
        WHERE p.prof_id = ANY($1) ORDER BY p.prof_id`,
      [professors],
    );
    sections.push(table("professors", rows));
  }

  const courses = ids("Course");
  if (courses.length) {
    const rows = await sql(
      `SELECT c.course_id, c.name, d.name AS dept, c.credits, c.prereq_course_id
         FROM courses c
         LEFT JOIN departments d ON d.dept_id = c.dept_id
        WHERE c.course_id = ANY($1) ORDER BY c.course_id`,
      [courses],
    );
    sections.push(table("courses", rows));
  }

  return (
    sections.join("\n\n") || "RDB 조회 대상(학생·교수·과목)을 찾지 못했습니다."
  );
}

// Qdrant: PDF 의미 검색 (documents + pdf_documents)
async function vectorSearch(question: string) {
  const hits = await searchDocs(question, { limit: 5 });
  if (hits.length === 0) return "관련 문서를 찾지 못했습니다.";
  return hits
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
}

// Iceberg: CDC 변경 이력 / PDF 청크 보관 현황
async function lakeHistory(entities: Entity[]) {
  const sections: string[] = [];

  const students = entities.filter((e) => e.label === "Student");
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

  const professors = entities.filter((e) => e.label === "Professor");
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
    const rows = await trinoQuery(
      `SELECT split_part(file_name, '_', 1) AS kind,
              count(DISTINCT file_name) AS files, count(*) AS chunks
         FROM iceberg.pdf.document_chunks
        GROUP BY 1 ORDER BY 1`,
    );
    sections.push(table("iceberg.pdf.document_chunks", rows));
  }
  return sections.join("\n\n");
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
