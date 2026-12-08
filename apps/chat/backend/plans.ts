// planner: 질문 조건 → 탐색 계획(정해진 쿼리 템플릿의 순서)
//
// SQL/Cypher 는 LLM 이 쓰지 않는다. 계획마다 파라미터 쿼리를 정해 두고 순서대로 실행한다.
// 숫자 계산(합계, 근속, 규정 대조)도 여기서 끝내고, LLM 은 근거(facts)로 문장만 쓴다.
import { cypher } from "./datasources/graph";
import { sql } from "./datasources/rdb";
import { searchDocs } from "./datasources/vector";
import {
  loadDocTexts,
  parseReceipt,
  parseScholarshipCert,
  type Receipt,
} from "./lib/documents";
import { describe, type Entity, type Resolved } from "./lib/entities";
import {
  asOfDate,
  currentTerm,
  nextTerm,
  prevTerm,
  sameTerm,
  type Term,
  tenure,
  termLabel,
} from "./lib/time";
import { formatWon, Trace } from "./lib/trace";

export type PlanContext = {
  question: string;
  r: Resolved;
  /** 질문에 학기 표현이 있으면 그 학기 */
  term?: Term;
  trace: Trace;
};

export type Plan = {
  name: string;
  /** 탐색 과정 제목 */
  title: string;
  /** 학생 1명이 정해져야 실행할 수 있는 계획 (동명이인이면 되묻는다) */
  needsStudent?: boolean;
  match: (q: string, r: Resolved) => boolean;
  run: (ctx: PlanContext) => Promise<void>;
};

const RULE_DOC_TYPES = ["academic_rule", "dorm_rule", "scholarship_rule"];

// ---------------------------------------------------------------------------
// 공통 단계
// ---------------------------------------------------------------------------

async function findAdvisors(trace: Trace, student: Entity) {
  const rows = await trace.step(
    "graph_query",
    "Cypher",
    "지도교수 찾기",
    "MATCH (:Student {id:$sid})-[:ADVISED_BY]->(p:Professor) RETURN p.id, p.name",
    () =>
      cypher<{ id: string; name: string }>(
        `MATCH (:Student {id: $sid})-[:ADVISED_BY]->(p:Professor)
         RETURN p.id AS id, p.name AS name`,
        { sid: student.id },
      ),
    (rows) => rows.map((p) => `${p.id} ${p.name}`).join(", ") || "없음",
  );
  trace.conclude(
    `${describe(student)} 학생의 지도교수는 ${rows.map((p) => `${p.name} 교수`).join(", ") || "없음"}이다.`,
  );
  return rows;
}

type ProfRow = {
  prof_id: string;
  name: string;
  dept: string;
  position: string;
  hire_date: string;
  retire_date: string | null;
};

/** 교수 속성(RDB) 조회 + 근속 계산 */
async function professorTenure(trace: Trace, profIds: string[]) {
  if (profIds.length === 0) return [];
  const rows = await trace.step(
    "sql_query",
    "SQL",
    "교수 소속·임용일·퇴직일 조회",
    "SELECT p.name, d.name AS dept, position, hire_date, retire_date FROM professors p JOIN departments d ... WHERE prof_id = ANY($1)",
    () =>
      sql<ProfRow>(
        `SELECT p.prof_id, p.name, d.name AS dept, p.position,
                p.hire_date, p.retire_date
           FROM professors p LEFT JOIN departments d USING (dept_id)
          WHERE p.prof_id = ANY($1) ORDER BY p.prof_id`,
        [profIds],
      ),
    (rows) =>
      rows
        .map(
          (p) =>
            `${p.name} ${p.dept} ${p.position}, ${p.hire_date} ~ ${p.retire_date ?? "재직 중"}`,
        )
        .join(" / "),
  );

  const computed = await trace.step(
    "synthesizer",
    "계산",
    "근속 기간 계산",
    `(퇴직일 또는 기준일 ${asOfDate()}) - 임용일`,
    () => rows.map((p) => ({ ...p, t: tenure(p.hire_date, p.retire_date) })),
    (rows) => rows.map((p) => `${p.name} ${p.t.text}`).join(", "),
  );
  for (const p of computed) {
    trace.conclude(
      `${p.name} 교수: ${p.dept} ${p.position}. ${p.hire_date} 임용, ` +
        (p.retire_date
          ? `${p.retire_date} 퇴직까지 ${p.t.text} 근무 (퇴직일 기준으로 계산).`
          : `현재 재직 중이며 ${p.t.text}째 근무 중.`),
    );
  }
  return computed;
}

/** 학생의 기숙사 영수증 전부 (top-k 검색 아님) + 금액 추출 */
async function loadReceipts(trace: Trace, student: Entity) {
  const expected = await trace.step(
    "sql_query",
    "SQL",
    "영수증 문서 목록 (누락 확인용 기대 건수)",
    "SELECT doc_id, title FROM documents WHERE owner_id=$1 AND doc_type='dorm_receipt'",
    () =>
      sql<{ doc_id: string; title: string }>(
        `SELECT doc_id, title FROM documents
          WHERE owner_id = $1 AND doc_type = 'dorm_receipt' ORDER BY doc_id`,
        [student.id],
      ),
    (rows) => `${rows.length}건`,
  );

  const receipts = await trace.step(
    "doc_aggregate",
    "Qdrant scroll",
    "영수증 PDF 전부 가져와 금액 추출",
    `filter: owner_id='${student.id}' AND doc_type='dorm_receipt' (top-k 아님)`,
    async () => {
      const docs = await loadDocTexts({
        ownerIds: [student.id],
        docTypes: ["dorm_receipt"],
      });
      return docs
        .map(parseReceipt)
        .filter((r): r is Receipt => r !== null)
        .sort((a, b) => a.paidAt.localeCompare(b.paidAt));
    },
    (rows) =>
      `${rows.length}/${expected.length}건 추출 — ` +
      rows
        .map((r) => `${r.paidAt} ${r.item} ${formatWon(r.amount)}`)
        .join("; "),
  );

  if (receipts.length !== expected.length) {
    trace.fact(
      `주의: 영수증 문서 ${expected.length}건 중 ${receipts.length}건만 금액을 추출했다`,
    );
  }
  return receipts;
}

function receiptFact(r: Receipt) {
  const nights = r.unauthorizedNights
    ? `, 무단외박 ${r.unauthorizedNights}회`
    : "";
  return `- ${r.paidAt} ${r.item} ${formatWon(r.amount)} (${termLabel(r.term)}, 학기는 ${r.termSource}, ${r.kind}${nights})`;
}

async function searchRule(
  trace: Trace,
  query: string,
  docTypes: string[],
  limit = 1,
) {
  const hits = await trace.step(
    "doc_search",
    "Qdrant search",
    "규정 검색",
    `query='${query}', filter: doc_type IN (${docTypes.join(", ")})`,
    // 1위보다 점수가 크게 낮은 결과는 다른 주제라 근거에서 뺀다 (작은 LLM 이 헷갈리지 않게)
    async () => {
      const hits = await searchDocs(query, { docTypes, limit });
      const top = hits[0]?.score ?? 0;
      return hits.filter((h) => (h.score ?? 0) >= top - 0.12);
    },
    (hits) =>
      hits
        .map(
          (h) =>
            `${h.title} (score ${h.score?.toFixed(2)}): ${firstLines(h.content, 2)}`,
        )
        .join(" / ") || "없음",
  );
  for (const h of hits)
    trace.fact(`[${h.title}] ${h.content.replace(/\s+/g, " ")}`);
  return hits;
}

const firstLines = (text: string, n: number) =>
  text.split("\n").filter(Boolean).slice(0, n).join(" ").slice(0, 160);

/** 개설 과목 (RDB). profIds / courseIds 중 주어진 것으로 거른다 */
async function offeringsInTerm(
  trace: Trace,
  term: Term,
  { profIds, courseIds }: { profIds?: string[]; courseIds?: string[] },
) {
  return trace.step(
    "sql_query",
    "SQL",
    `${termLabel(term)} 개설 과목 확인`,
    `SELECT offering_id, c.name, prof_id FROM course_offerings JOIN courses ... WHERE year=${term.year} AND semester=${term.semester}`,
    () =>
      sql<{
        offering_id: string;
        course: string;
        prof_id: string;
        prof: string;
      }>(
        `SELECT o.offering_id, c.name AS course, o.prof_id, p.name AS prof
           FROM course_offerings o
           JOIN courses c USING (course_id)
           JOIN professors p USING (prof_id)
          WHERE o.year = $1 AND o.semester = $2
            AND ($3::text[] IS NULL OR o.prof_id = ANY($3))
            AND ($4::text[] IS NULL OR o.course_id = ANY($4))
          ORDER BY o.offering_id`,
        [term.year, term.semester, profIds ?? null, courseIds ?? null],
      ),
    (rows) =>
      rows.map((o) => `${o.offering_id} ${o.course}(${o.prof})`).join(", ") ||
      "없음",
  );
}

// ---------------------------------------------------------------------------
// 계획 (위에서부터 먼저 맞는 것을 쓴다)
// ---------------------------------------------------------------------------

const has = (re: RegExp) => (q: string) => re.test(q);
const TENURE = has(/근속|근무|재직|몇\s*년|얼마나\s*(일|계)/);
const PROF_WORD = has(/교수|선생/);

export const PLANS: Plan[] = [
  // 동명이인 + 지도교수 + 근속: 온톨로지 → RDB
  {
    name: "course_prof_tenure",
    title: "수강 과목 담당교수 근속",
    needsStudent: true,
    match: (q, r) =>
      r.students.length > 0 &&
      r.courses.length > 0 &&
      PROF_WORD(q) &&
      TENURE(q),
    run: async ({ r, trace }) => {
      const s = r.students[0];
      const rows = await trace.step(
        "graph_query",
        "Cypher",
        "수강한 분반과 담당교수 찾기",
        "MATCH (:Student {id:$sid})-[:ENROLLED_IN]->(o)-[:OFFERING_OF]->(c:Course), (p)-[:TEACHES]->(o) WHERE c.id IN $cids RETURN o, p",
        () =>
          cypher<{
            offering: string;
            label: string;
            profId: string;
            prof: string;
          }>(
            `MATCH (:Student {id: $sid})-[:ENROLLED_IN]->(o:Offering)-[:OFFERING_OF]->(c:Course)
              WHERE c.id IN $cids
             MATCH (p:Professor)-[:TEACHES]->(o)
             RETURN o.id AS offering, o.name AS label, p.id AS profId, p.name AS prof`,
            { sid: s.id, cids: r.courses.map((c) => c.id) },
          ),
        (rows) =>
          rows
            .map((o) => `${o.offering} ${o.label} ← ${o.profId} ${o.prof}`)
            .join(", ") || "수강 이력 없음",
      );
      for (const o of rows) {
        trace.conclude(
          `${describe(s)} 학생이 들은 ${o.label} 과목의 담당교수는 ${o.prof} 교수이다.`,
        );
      }
      if (rows.length === 0) {
        trace.conclude(
          `${describe(s)} 학생은 ${r.courses.map((c) => c.name).join(", ")} 과목을 수강한 기록이 없다.`,
        );
      }
      await professorTenure(trace, [...new Set(rows.map((o) => o.profId))]);
    },
  },

  // 공동연구 (PDF 에서 추출해 그래프에만 있는 관계): 온톨로지 → RDB
  {
    name: "collaborators",
    title: "공동연구 교수 탐색",
    needsStudent: true,
    match: (q, r) =>
      (r.students.length > 0 || r.professors.length > 0) &&
      /공동\s*연구|같이\s*연구|함께\s*연구|협업/.test(q),
    run: async ({ r, trace }) => {
      const base = r.students.length
        ? await findAdvisors(trace, r.students[0])
        : r.professors.map((p) => ({ id: p.id, name: p.name }));

      const rows = await trace.step(
        "graph_query",
        "Cypher",
        "공동연구 관계 따라가기",
        "MATCH (p:Professor)-[r:COLLABORATES_WITH]-(c:Professor) WHERE p.id IN $pids RETURN c.id, c.name, r.source",
        () =>
          cypher<{ from: string; id: string; name: string; source: string }>(
            `MATCH (p:Professor)-[r:COLLABORATES_WITH]-(c:Professor)
              WHERE p.id IN $pids
             RETURN p.name AS from, c.id AS id, c.name AS name, r.source AS source
             ORDER BY id`,
            { pids: base.map((p) => p.id) },
          ),
        (rows) =>
          rows.map((c) => `${c.id} ${c.name} (출처 ${c.source})`).join(", ") ||
          "없음",
      );
      for (const c of rows) {
        trace.conclude(
          `${c.from} 교수의 공동연구자: ${c.name} 교수 (연구실적서 PDF에서 추출한 관계, RDB 에는 없음).`,
        );
      }
      await professorTenure(
        trace,
        rows.map((c) => c.id),
      );
    },
  },

  // 지도교수 과목의 평가 방법: 온톨로지 → RDB → 온톨로지 → PDF
  {
    name: "course_evaluation",
    title: "강의 평가 방법 탐색",
    needsStudent: true,
    match: (q, r) =>
      (r.students.length > 0 ||
        r.courses.length > 0 ||
        r.professors.length > 0) &&
      /평가|성적\s*(산출|비율|반영)|시험\s*비율|채점/.test(q),
    run: async ({ r, trace, term }) => {
      const target = term ?? currentTerm();
      let offerings: { offering_id: string; course: string; prof: string }[];

      if (r.courses.length) {
        offerings = await offeringsInTerm(trace, target, {
          courseIds: r.courses.map((c) => c.id),
        });
      } else {
        const profs = r.professors.length
          ? r.professors.map((p) => ({ id: p.id, name: p.name }))
          : await findAdvisors(trace, r.students[0]);
        await trace.step(
          "graph_query",
          "Cypher",
          "교수가 가르치는 분반 찾기",
          "MATCH (p:Professor)-[:TEACHES]->(o:Offering) WHERE p.id IN $pids RETURN o.id, o.name",
          () =>
            cypher<{ id: string; name: string }>(
              `MATCH (p:Professor)-[:TEACHES]->(o:Offering) WHERE p.id IN $pids
               RETURN o.id AS id, o.name AS name ORDER BY id`,
              { pids: profs.map((p) => p.id) },
            ),
          (rows) => rows.map((o) => `${o.id} ${o.name}`).join(", ") || "없음",
        );
        offerings = await offeringsInTerm(trace, target, {
          profIds: profs.map((p) => p.id),
        });
      }
      if (offerings.length === 0) {
        trace.conclude(`${termLabel(target)}에 해당하는 개설 과목이 없다.`);
        return;
      }

      const docs = await trace.step(
        "graph_query",
        "Cypher",
        "분반의 강의계획서 문서 찾기",
        "MATCH (o:Offering)-[:HAS_DOCUMENT]->(d:Document) WHERE o.id IN $oids RETURN d.id, d.name",
        () =>
          cypher<{ offering: string; id: string; name: string }>(
            `MATCH (o:Offering)-[:HAS_DOCUMENT]->(d:Document) WHERE o.id IN $oids
             RETURN o.id AS offering, d.id AS id, d.name AS name`,
            { oids: offerings.map((o) => o.offering_id) },
          ),
        (rows) => rows.map((d) => `${d.id} ${d.name}`).join(", ") || "없음",
      );

      for (const o of offerings) {
        trace.conclude(
          `${termLabel(target)}에 ${o.prof} 교수가 가르치는 과목은 ${o.course}이다.`,
        );
      }
      for (const d of docs) {
        const hits = await trace.step(
          "doc_search",
          "Qdrant search",
          `${d.name}에서 평가 항목 찾기`,
          `query='평가 방법 비율', filter: doc_id='${d.id}'`,
          () =>
            searchDocs("평가 방법 중간고사 기말고사 비율", {
              docIds: [d.id],
              limit: 1,
            }),
          (hits) =>
            hits
              .map((h) => h.content.replace(/\s+/g, " ").slice(0, 160))
              .join(" / ") || "없음",
        );
        for (const h of hits) {
          const items = [
            ...h.content.matchAll(/([가-힣A-Za-z ]+?),\s*1\s*=\s*(\d+%)/g),
          ]
            .map((m) => `${m[1].trim()} ${m[2]}`)
            .concat(
              [
                ...h.content.matchAll(/\|\s*([^|\n]+?)\s*\|\s*(\d+%)\s*\|/g),
              ].map((m) => `${m[1].trim()} ${m[2]}`),
            );
          if (items.length)
            trace.conclude(
              `${d.name}의 평가 방법: ${[...new Set(items)].join(", ")}.`,
            );
          trace.fact(`[${d.name}] ${h.content.replace(/\s+/g, " ")}`);
        }
      }
    },
  },

  // 위약금 규정 대조: PDF(영수증) → PDF(규정) → 계산
  {
    name: "penalty_check",
    title: "위약금 규정 대조",
    needsStudent: true,
    match: (q, r) => r.students.length > 0 && /위약금|벌금|무단\s*외박/.test(q),
    run: async ({ r, trace }) => {
      const s = r.students[0];
      const penalties = (await loadReceipts(trace, s)).filter((x) =>
        x.item.includes("위약금"),
      );
      const rules = await searchRule(trace, "무단외박 위약금 기준", [
        "dorm_rule",
      ]);
      const perNight = Number(
        rules
          .map((h) => h.content.match(/1회당\s*위약금\s*([\d,]+)\s*원/)?.[1])
          .find(Boolean)
          ?.replaceAll(",", "") ?? NaN,
      );

      await trace
        .step(
          "synthesizer",
          "계산",
          "규정 금액과 대조",
          `1회당 ${Number.isNaN(perNight) ? "?" : formatWon(perNight)} × 무단외박 횟수 = 영수증 금액?`,
          () =>
            penalties.map((p) => {
              const expected = perNight * (p.unauthorizedNights ?? 0);
              return { p, expected, ok: expected === p.amount };
            }),
          (rows) =>
            rows
              .map(
                ({ p, expected, ok }) =>
                  `${p.paidAt} ${formatWon(expected)} ${ok ? "=" : "≠"} ${formatWon(p.amount)}`,
              )
              .join("; ") || "위약금 영수증 없음",
        )
        .then((rows) => {
          if (rows.length === 0)
            trace.conclude(`${describe(s)} 학생의 위약금 영수증이 없다.`);
          for (const { p, expected, ok } of rows) {
            const article =
              rules
                .map(
                  (h) => h.content.match(/(제\d+조\([^)]*\))[^제]*?1회당/)?.[1],
                )
                .find(Boolean) ?? "생활관 운영규정";
            trace.conclude(
              `${ok ? "규정대로 부과되었다" : "규정과 다르게 부과되었다"}. ` +
                `${p.paidAt} 위약금 영수증은 무단외박 ${p.unauthorizedNights ?? "?"}회에 ${formatWon(p.amount)}이고, ` +
                `${article}에 따르면 1회당 ${formatWon(perNight)} × ${p.unauthorizedNights ?? "?"}회 = ${formatWon(expected)}이다.`,
            );
          }
        });
    },
  },

  // 납부 이상 탐지: 온톨로지(거주) → RDB(관리비) → PDF(영수증) → PDF(규정) → 대조
  {
    name: "dorm_anomaly",
    title: "기숙사 납부 내역 점검",
    needsStudent: true,
    match: (q, r) =>
      r.students.length > 0 &&
      /기숙사|생활관|납부|수납/.test(q) &&
      /이상|문제|점검|확인|정상|맞|잘못/.test(q),
    run: async ({ r, trace, term }) => {
      const s = r.students[0];
      const target = term ?? currentTerm();

      const stays = await trace.step(
        "graph_query",
        "Cypher",
        "거주 이력 찾기",
        "MATCH (:Student {id:$sid})-[l:LIVES_IN]->(d:Dorm) RETURN d.id, d.name, l.year, l.semester",
        () =>
          cypher<{
            dormId: string;
            dorm: string;
            year: number;
            semester: 1 | 2;
          }>(
            `MATCH (:Student {id: $sid})-[l:LIVES_IN]->(d:Dorm)
             RETURN d.id AS dormId, d.name AS dorm, l.year AS year, l.semester AS semester
             ORDER BY year, semester`,
            { sid: s.id },
          ),
        (rows) =>
          rows.map((l) => `${l.dorm} ${l.year}-${l.semester}`).join(", ") ||
          "없음",
      );
      const current = stays.find((l) => sameTerm(l, target));
      const livedBefore = stays.some((l) => sameTerm(l, prevTerm(target)));
      trace.fact(
        `${describe(s)} 거주 이력: ${stays.map((l) => `${l.dorm} ${l.year}-${l.semester}학기`).join(", ") || "없음"}`,
      );
      if (!current) {
        trace.fact(`${termLabel(target)}에는 생활관 거주 기록이 없다`);
        return;
      }

      const [dorm] = await trace.step(
        "sql_query",
        "SQL",
        "생활관 학기당 관리비 조회",
        "SELECT name, semester_fee FROM dormitories WHERE dorm_id=$1",
        () =>
          sql<{ name: string; semester_fee: number }>(
            "SELECT name, semester_fee FROM dormitories WHERE dorm_id = $1",
            [current.dormId],
          ),
        (rows) =>
          rows.map((d) => `${d.name} ${formatWon(d.semester_fee)}`).join(""),
      );

      const receipts = (await loadReceipts(trace, s)).filter((x) =>
        sameTerm(x.term, target),
      );
      const rules = await searchRule(
        trace,
        "식비 보증금 재입사자 관리비 납부",
        ["dorm_rule"],
        2,
      );
      const ruleText = rules.map((h) => h.content).join("\n");
      const mealFee = Number(
        ruleText
          .match(/식비는\s*학기당\s*([\d,]+)\s*원/)?.[1]
          .replaceAll(",", "") ?? NaN,
      );

      await trace
        .step(
          "synthesizer",
          "계산",
          "규정·관리비와 대조",
          "관리비 = semester_fee? 식비 = 학기당 식비? 보증금 대상(직전 학기 연속 거주 아님)?",
          () => {
            const sum = (pred: (x: Receipt) => boolean) =>
              receipts.filter(pred).reduce((acc, x) => acc + x.amount, 0);
            const fee = sum((x) => x.item.includes("기숙사비"));
            const meal = sum((x) => x.item.startsWith("식비"));
            const deposit = sum((x) => x.item.includes("보증금"));
            const penalty = sum((x) => x.item.includes("위약금"));
            return [
              {
                label: "관리비",
                ok: fee === dorm.semester_fee,
                text: `${formatWon(fee)} (규정·RDB ${formatWon(dorm.semester_fee)})`,
              },
              {
                label: "식비",
                ok: Number.isNaN(mealFee) || meal === mealFee,
                text: `${formatWon(meal)} (규정 학기당 ${Number.isNaN(mealFee) ? "?" : formatWon(mealFee)}, 환불 반영)`,
              },
              livedBefore
                ? {
                    label: "보증금",
                    ok: deposit === 0,
                    text: deposit
                      ? `${formatWon(deposit)} 납부 — 직전 학기(${termLabel(prevTerm(target))})부터 연속 거주한 재입사자라 면제 대상 → 중복 수납 의심`
                      : `납부 없음 — 연속 거주 재입사자로 면제 대상, 정상`,
                  }
                : {
                    label: "보증금",
                    ok: deposit > 0,
                    text: deposit
                      ? `${formatWon(deposit)} 납부 — 신규 입사자로 납부 대상, 정상`
                      : "납부 영수증 없음 — 신규 입사자인데 보증금 영수증이 없음",
                  },
              ...(penalty
                ? [
                    {
                      label: "위약금",
                      ok: true,
                      text: `${formatWon(penalty)} 별도 부과 (규정 대조는 위약금 질문으로 확인)`,
                    },
                  ]
                : []),
            ];
          },
          (checks) =>
            checks.map((c) => `${c.label} ${c.ok ? "✓" : "✗"}`).join(" / "),
        )
        .then((checks) => {
          const bad = checks.filter((c) => !c.ok);
          trace.conclude(
            bad.length
              ? `${termLabel(target)} ${describe(s)} 학생의 생활관(${current.dorm}) 납부 내역에서 이상한 점 ${bad.length}건: ${bad.map((c) => c.label).join(", ")}.`
              : `${termLabel(target)} ${describe(s)} 학생의 생활관(${current.dorm}) 납부 내역은 규정과 모두 일치한다.`,
          );
          checks.forEach((c) =>
            trace.conclude(`${c.label}: ${c.ok ? "정상" : "이상"}. ${c.text}`),
          );
          trace.fact(`${termLabel(target)} 영수증 ${receipts.length}건:`);
          receipts.forEach((x) => trace.fact(receiptFact(x)));
        });
    },
  },

  // 기숙사 납부 합계: RDB(기대 건수) → PDF scroll(전체) → 합산
  {
    name: "dorm_sum",
    title: "기숙사 납부 합계",
    needsStudent: true,
    match: (q, r) =>
      r.students.length > 0 &&
      /기숙사|생활관|영수증/.test(q) &&
      /총|합계|합|얼마|낸\s*돈|납부|금액/.test(q),
    run: async ({ r, trace, term }) => {
      const s = r.students[0];
      const receipts = await loadReceipts(trace, s);
      const targets = term
        ? receipts.filter((x) => sameTerm(x.term, term))
        : receipts;

      await trace
        .step(
          "synthesizer",
          "계산",
          "합계 계산",
          `sum(amount)${term ? ` WHERE 학기=${termLabel(term)}` : " (학기별 소계 포함)"}, 환불은 음수`,
          () => {
            const total = targets.reduce((acc, x) => acc + x.amount, 0);
            const byTerm = new Map<string, number>();
            for (const x of targets) {
              byTerm.set(
                termLabel(x.term),
                (byTerm.get(termLabel(x.term)) ?? 0) + x.amount,
              );
            }
            return { total, byTerm };
          },
          ({ total, byTerm }) =>
            `${targets.length}건 합계 ${formatWon(total)} (${[...byTerm].map(([k, v]) => `${k} ${formatWon(v)}`).join(", ")})`,
        )
        .then(({ total, byTerm }) => {
          const refund = targets.filter((x) => x.amount < 0);
          trace.conclude(
            `${describe(s)} 학생의 ${term ? `${termLabel(term)} ` : ""}기숙사 관련 영수증은 ${targets.length}건, 총 ${formatWon(total)}이다.`,
          );
          if (!term) {
            trace.conclude(
              `학기별로는 ${[...byTerm].map(([k, v]) => `${k} ${formatWon(v)}`).join(", ")}이다.`,
            );
          }
          if (refund.length) {
            trace.conclude(
              `${refund.map((x) => `${x.item} ${formatWon(-x.amount)}`).join(", ")}을 뺀 실납부액이다.`,
            );
          }
          trace.fact(`영수증 ${targets.length}건:`);
          targets.forEach((x) => trace.fact(receiptFact(x)));
        });
    },
  },

  // 장학금 반영 확인: PDF(증명서) → RDB(등록금) → PDF(규정) → 대조
  {
    name: "scholarship_check",
    title: "장학금 반영 확인",
    needsStudent: true,
    match: (q, r) => r.students.length > 0 && /장학/.test(q),
    run: async ({ r, trace, term }) => {
      const s = r.students[0];
      const certs = await trace.step(
        "doc_aggregate",
        "Qdrant scroll",
        "장학금 수혜 증명서 PDF 읽기",
        `filter: owner_id='${s.id}' AND doc_type='scholarship_cert'`,
        async () => {
          const docs = await loadDocTexts({
            ownerIds: [s.id],
            docTypes: ["scholarship_cert"],
          });
          return docs
            .map(parseScholarshipCert)
            .filter((c) => c !== null)
            .filter((c) => !term || sameTerm(c.term, term));
        },
        (rows) =>
          rows
            .map((c) => `${termLabel(c.term)} ${c.name} ${formatWon(c.amount)}`)
            .join(", ") || "없음",
      );
      if (certs.length === 0) {
        trace.fact(`${describe(s)} 학생의 장학금 수혜 증명서가 없다`);
        return;
      }

      const payments = await trace.step(
        "sql_query",
        "SQL",
        "해당 학기 등록금 납부 내역 조회",
        "SELECT year, semester, tuition, discount, paid_amount FROM tuition_payments WHERE student_id=$1",
        () =>
          sql<{
            year: number;
            semester: number;
            tuition: number;
            discount: number;
            paid_amount: number;
          }>(
            `SELECT year, semester, tuition, discount, paid_amount
               FROM tuition_payments WHERE student_id = $1 ORDER BY year, semester`,
            [s.id],
          ),
        (rows) =>
          rows
            .filter((p) =>
              certs.some(
                (c) => c.term.year === p.year && c.term.semester === p.semester,
              ),
            )
            .map(
              (p) =>
                `${p.year}-${p.semester} 등록금 ${formatWon(p.tuition)}, 감면 ${formatWon(p.discount)}, 납부 ${formatWon(p.paid_amount)}`,
            )
            .join(" / "),
      );

      for (const c of certs) {
        const rules = await searchRule(
          trace,
          `${c.name} 등록금 감면`,
          ["scholarship_rule"],
          2,
        );
        const baseName = c.name.replace(/\(.*\)/, "");
        const sentence = rules
          .flatMap((h) => h.content.split(/(?=제\d+조)/))
          .find((x) => x.includes(baseName));
        const unrelated = sentence?.includes("무관") ?? false;
        const p = payments.find(
          (x) => x.year === c.term.year && x.semester === c.term.semester,
        );

        await trace
          .step(
            "synthesizer",
            "계산",
            "증명서 금액과 등록금 감면액 대조",
            `${c.name}: 장학금액 ${formatWon(c.amount)} vs 감면 ${p ? formatWon(p.discount) : "?"}${unrelated ? " (규정상 등록금 감면과 무관)" : ""}`,
            () => {
              if (!p) return "해당 학기 등록금 납부 내역이 없어 확인할 수 없다";
              if (unrelated) {
                return p.discount === 0
                  ? "정상이다. 이 장학금은 규정상 등록금 감면과 무관하게 별도 지급하므로 감면 0원이 맞다"
                  : `확인이 필요하다. 규정상 등록금 감면과 무관한 장학금인데 ${formatWon(p.discount)}이 감면되었다`;
              }
              return p.discount === c.amount
                ? "정상 반영되었다"
                : `반영 금액이 다르다. 감면액 ${formatWon(p.discount)}이 장학금액 ${formatWon(c.amount)}보다 ${formatWon(c.amount - p.discount)} 적다`;
            },
            (v) => v,
          )
          .then((verdict) => {
            trace.conclude(
              `${verdict}. ${describe(s)} 학생의 ${termLabel(c.term)} ${c.name} ${formatWon(c.amount)}(증명서 ${c.docId})` +
                (p
                  ? `에 대해 등록금 ${formatWon(p.tuition)}에서 ${formatWon(p.discount)}이 감면되어 ${formatWon(p.paid_amount)}을 납부했다.`
                  : "."),
            );
            if (sentence)
              trace.conclude(
                `관련 규정: ${sentence.replace(/\s+/g, " ").trim()}`,
              );
          });
      }
    },
  },

  // 수강 가능 과목: RDB(이수 내역) → 온톨로지(선수과목 그래프) → PDF(학칙) → 계산
  {
    name: "eligible_courses",
    title: "수강 가능 과목 판단",
    needsStudent: true,
    match: (q, r) =>
      r.students.length > 0 &&
      /들을\s*수|수강\s*(가능|할\s*수|신청)|들을\s*만한|수강할/.test(q),
    run: async ({ r, trace, term }) => {
      const s = r.students[0];
      const target = term ?? nextTerm(currentTerm());

      const history = await trace.step(
        "sql_query",
        "SQL",
        "수강·이수 내역 조회",
        "SELECT o.course_id, c.name, e.grade FROM enrollments e JOIN course_offerings o ... WHERE student_id=$1",
        () =>
          sql<{
            course_id: string;
            name: string;
            grade: string | null;
            year: number;
            semester: number;
          }>(
            `SELECT o.course_id, c.name, e.grade, o.year, o.semester
               FROM enrollments e
               JOIN course_offerings o USING (offering_id)
               JOIN courses c USING (course_id)
              WHERE e.student_id = $1 ORDER BY o.year, o.semester`,
            [s.id],
          ),
        (rows) =>
          rows.map((h) => `${h.name}(${h.grade ?? "수강 중"})`).join(", ") ||
          "없음",
      );
      const passed = new Set(
        history
          .filter((h) => h.grade && h.grade !== "F")
          .map((h) => h.course_id),
      );
      const inProgress = new Set(
        history.filter((h) => !h.grade).map((h) => h.course_id),
      );

      const courses = await trace.step(
        "graph_query",
        "Cypher",
        "소속 학과 과목의 선수과목 관계",
        "MATCH (c:Course)-[:OFFERED_BY]->(:Department {id:$dept}) OPTIONAL MATCH (pre:Course)-[:PREREQUISITE_OF]->(c) RETURN c, collect(pre)",
        () =>
          cypher<{
            id: string;
            name: string;
            prereqs: { id: string; name: string }[];
          }>(
            `MATCH (c:Course)-[:OFFERED_BY]->(:Department {id: $dept})
             OPTIONAL MATCH (pre:Course)-[:PREREQUISITE_OF]->(c)
             RETURN c.id AS id, c.name AS name,
                    [x IN collect(pre) WHERE x IS NOT NULL | {id: x.id, name: x.name}] AS prereqs
             ORDER BY id`,
            { dept: s.deptId },
          ),
        (rows) =>
          rows
            .map(
              (c) =>
                `${c.name}${c.prereqs.length ? `(선수 ${c.prereqs.map((p) => p.name).join(",")})` : ""}`,
            )
            .join(", "),
      );

      await searchRule(trace, "선수과목 이수 조건", ["academic_rule"]);

      await trace
        .step(
          "synthesizer",
          "계산",
          "과목별 수강 가능 여부 판단",
          "이수(F 제외)·수강 중 과목은 제외, 선수과목을 모두 이수했으면 가능",
          () =>
            courses.map((c) => {
              if (passed.has(c.id)) return { c, status: "이수 완료" };
              if (inProgress.has(c.id)) return { c, status: "현재 수강 중" };
              const missing = c.prereqs.filter((p) => !passed.has(p.id));
              return missing.length
                ? {
                    c,
                    status: `불가 (선수과목 ${missing.map((p) => p.name).join(", ")} 미이수)`,
                  }
                : { c, status: "수강 가능" };
            }),
          (rows) =>
            rows.map(({ c, status }) => `${c.name}: ${status}`).join(", "),
        )
        .then((rows) => {
          const ok = rows
            .filter((x) => x.status === "수강 가능")
            .map((x) => x.c.name);
          const no = rows.filter((x) => x.status.startsWith("불가"));
          trace.conclude(
            `${describe(s)} 학생이 ${termLabel(target)}에 들을 수 있는 전공 과목: ${ok.join(", ") || "없음"}.`,
          );
          for (const x of no)
            trace.conclude(
              `${x.c.name}은 ${x.status.replace(/^불가 \((.*)\)$/, "$1")}로 들을 수 없다.`,
            );
          trace.fact(
            `이수 과목: ${
              history
                .filter((h) => passed.has(h.course_id))
                .map((h) => `${h.name}(${h.grade})`)
                .join(", ") || "없음"
            }`,
          );
          rows.forEach(({ c, status }) =>
            trace.fact(`- ${c.name}(${c.id}): ${status}`),
          );
        });
    },
  },

  // 연구분야 → 교수 → 이번 학기 강의: 온톨로지(PDF 유래) → RDB
  {
    name: "research_teaching",
    title: "연구분야 교수 탐색",
    match: (q, r) => r.topics.length > 0 && /연구/.test(q),
    run: async ({ question, r, trace, term }) => {
      const profs = await trace.step(
        "graph_query",
        "Cypher",
        "연구분야로 교수 찾기",
        "MATCH (p:Professor)-[r:RESEARCHES]->(t:ResearchTopic) WHERE t.id IN $tids RETURN p.id, p.name, r.source",
        () =>
          cypher<{ id: string; name: string; topic: string; source: string }>(
            `MATCH (p:Professor)-[r:RESEARCHES]->(t:ResearchTopic) WHERE t.id IN $tids
             RETURN p.id AS id, p.name AS name, t.name AS topic, r.source AS source ORDER BY id`,
            { tids: r.topics.map((t) => t.id) },
          ),
        (rows) =>
          rows.map((p) => `${p.id} ${p.name}`).join(", ") +
          ` (출처 ${rows[0]?.source ?? "-"})`,
      );
      trace.conclude(
        `${r.topics.map((t) => t.name).join(", ")}을 연구하는 교수는 ${profs.map((p) => p.name).join(", ") || "없음"}이다 (연구실적서 PDF에서 추출한 관계).`,
      );

      if (/강의|가르치|수업|과목|개설/.test(question) && profs.length) {
        const target = term ?? currentTerm();
        const offerings = await offeringsInTerm(trace, target, {
          profIds: profs.map((p) => p.id),
        });
        trace.conclude(
          offerings.length
            ? `이 중 ${termLabel(target)}에 강의하는 교수: ${offerings.map((o) => `${o.prof}(${o.course})`).join(", ")}.`
            : `이 교수들은 ${termLabel(target)}에 개설한 과목이 없다.`,
        );
        const teaching = new Set(offerings.map((o) => o.prof_id));
        const idle = profs.filter((p) => !teaching.has(p.id));
        if (idle.length)
          trace.conclude(
            `${termLabel(target)}에 강의가 없는 교수: ${idle.map((p) => p.name).join(", ")}.`,
          );
      }
    },
  },

  // 학과 → 교수 목록 → 근속: RDB
  {
    name: "advisor_tenure",
    title: "지도교수 근속 기간",
    needsStudent: true,
    match: (q, r) => r.students.length > 0 && PROF_WORD(q) && TENURE(q),
    run: async ({ r, trace }) => {
      const advisors = await findAdvisors(trace, r.students[0]);
      await professorTenure(
        trace,
        advisors.map((a) => a.id),
      );
    },
  },

  {
    name: "professor_tenure",
    title: "교수 근속 기간",
    match: (q, r) => r.professors.length > 0 && TENURE(q),
    run: async ({ r, trace }) => {
      await professorTenure(
        trace,
        r.professors.map((p) => p.id),
      );
    },
  },

  // 규정 질문 (개인 정보 없음): PDF 만
  {
    name: "rule_search",
    title: "규정 검색",
    match: (q, r) =>
      r.students.length === 0 &&
      r.professors.length === 0 &&
      /규정|학칙|규칙|기준|최대|최소|몇\s*(년|학점|회|번|점|개월)|가능|조건|절차|어떻게|언제|얼마/.test(
        q,
      ),
    run: async ({ question, trace }) => {
      await searchRule(trace, question, RULE_DOC_TYPES, 3);
    },
  },
];

/** 어떤 계획에도 맞지 않지만 엔티티가 있을 때: 주변 관계 + 기본 정보 + 관련 문서를 넓게 모은다 */
export const EXPLORE_PLAN: Plan = {
  name: "explore",
  title: "관련 데이터 탐색",
  match: () => true,
  run: async ({ question, r, trace }) => {
    const main = [
      ...r.students,
      ...r.professors,
      ...r.courses,
      ...r.topics,
      ...r.dorms,
    ].slice(0, 2);
    for (const e of main) {
      const rows = await trace.step(
        "graph_query",
        "Cypher",
        `${e.name} 주변 관계`,
        "MATCH (n {id:$id})-[r]-(m) WHERE m.id IS NOT NULL RETURN type(r), m.id, m.name LIMIT 25",
        () =>
          cypher<{
            rel: string;
            out: boolean;
            label: string;
            id: string;
            name: string;
          }>(
            `MATCH (n {id: $id})-[r]-(m) WHERE m.id IS NOT NULL
             RETURN type(r) AS rel, startNode(r) = n AS out, labels(m)[0] AS label,
                    m.id AS id, m.name AS name
             ORDER BY rel, id LIMIT 25`,
            { id: e.id },
          ),
        (rows) => `${rows.length}개 관계`,
      );
      trace.fact(
        `${describe(e)} 관계: ` +
          rows
            .map(
              (x) =>
                `${x.out ? "" : "←"}${x.rel} ${x.label} ${x.name}(${x.id})`,
            )
            .join("; "),
      );
    }

    const ownerIds = [...r.students, ...r.professors].map((p) => p.id);
    const hits = await trace.step(
      "doc_search",
      "Qdrant search",
      "관련 문서 검색",
      `query='${question}'${ownerIds.length ? `, filter: owner_id IN (${ownerIds.join(", ")})` : ""}`,
      () =>
        searchDocs(question, {
          ownerIds: ownerIds.length ? ownerIds : undefined,
          limit: 3,
        }),
      (hits) =>
        hits
          .map((h) => `${h.title} (score ${h.score?.toFixed(2)})`)
          .join(", ") || "없음",
    );
    for (const h of hits)
      trace.fact(
        `[${h.title}] ${h.content.replace(/\s+/g, " ").slice(0, 400)}`,
      );
  },
};

export function choosePlan(question: string, r: Resolved): Plan | undefined {
  const plan = PLANS.find((p) => p.match(question, r));
  if (plan) return plan;
  const hasEntity =
    r.students.length +
      r.professors.length +
      r.courses.length +
      r.topics.length +
      r.dorms.length >
    0;
  return hasEntity ? EXPLORE_PLAN : undefined;
}

export const findPlan = (name: string) =>
  [...PLANS, EXPLORE_PLAN].find((p) => p.name === name);
