// entity_resolver: 질문 속 학생 · 교수 · 과목 · 연구분야 · 학과 · 생활관을 ID 로 바꾼다
import { cypher } from "../datasources/graph";
import { sql } from "../datasources/rdb";

export type EntityLabel =
  | "Student"
  | "Professor"
  | "Course"
  | "ResearchTopic"
  | "Department"
  | "Dorm";

export type Entity = {
  label: EntityLabel;
  id: string;
  name: string;
  deptId?: string;
  deptName?: string;
};

export type Resolved = {
  students: Entity[];
  professors: Entity[];
  courses: Entity[];
  topics: Entity[];
  depts: Entity[];
  dorms: Entity[];
};

export const EMPTY_RESOLVED: Resolved = {
  students: [],
  professors: [],
  courses: [],
  topics: [],
  depts: [],
  dorms: [],
};

// 학과 약칭. 정식 이름·'과'를 뗀 이름은 자동으로 추가된다
const DEPT_ALIASES: Record<string, string[]> = {
  컴퓨터공학과: ["컴공", "컴퓨터과"],
  전자공학과: ["전자과", "전자"],
  경영학과: ["경영"],
  국어국문학과: ["국문과", "국문"],
};

type Dictionary = { at: number; terms: [string, Entity[]][] };
let dictionary: Dictionary | undefined;

/** 용어(이름·ID·별칭) → 엔티티 사전. 5분 캐시 */
async function loadDictionary(): Promise<Dictionary> {
  if (dictionary && Date.now() - dictionary.at < 5 * 60_000) return dictionary;

  // 속성(학과 등)은 RDB 가 정답, 연구분야는 PDF 에서 뽑아 그래프에만 있다
  const [students, professors, courses, depts, dorms, topics] =
    await Promise.all([
      sql<Entity>(
        `SELECT 'Student' AS label, s.student_id AS id, s.name,
                s.dept_id AS "deptId", d.name AS "deptName"
           FROM students s LEFT JOIN departments d USING (dept_id)`,
      ),
      sql<Entity>(
        `SELECT 'Professor' AS label, p.prof_id AS id, p.name,
                p.dept_id AS "deptId", d.name AS "deptName"
           FROM professors p LEFT JOIN departments d USING (dept_id)`,
      ),
      sql<Entity>(
        `SELECT 'Course' AS label, c.course_id AS id, c.name,
                c.dept_id AS "deptId", d.name AS "deptName"
           FROM courses c LEFT JOIN departments d USING (dept_id)`,
      ),
      sql<Entity>(
        `SELECT 'Department' AS label, dept_id AS id, name,
                dept_id AS "deptId", name AS "deptName"
           FROM departments`,
      ),
      sql<Entity>(
        `SELECT 'Dorm' AS label, dorm_id AS id, name FROM dormitories`,
      ),
      cypher<Entity>(
        `MATCH (t:ResearchTopic)
         RETURN 'ResearchTopic' AS label, t.id AS id, t.name AS name`,
      ),
    ]);

  const map = new Map<string, Entity[]>();
  const add = (term: string, entity: Entity) => {
    if (term.length < 2) return;
    const list = map.get(term) ?? [];
    if (!list.some((e) => e.label === entity.label && e.id === entity.id)) {
      list.push(entity);
    }
    map.set(term, list);
  };

  for (const e of [
    ...students,
    ...professors,
    ...courses,
    ...dorms,
    ...topics,
  ]) {
    add(e.name, e);
    if (e.label !== "ResearchTopic") add(e.id, e);
  }
  for (const d of depts) {
    add(d.name, d);
    add(d.name.replace(/과$/, ""), d);
    for (const alias of DEPT_ALIASES[d.name] ?? []) add(alias, d);
  }

  // 긴 용어부터 매칭해야 '인공지능' 이 다른 단어 안에서 먼저 잡히지 않는다
  const terms = [...map.entries()].sort((a, b) => b[0].length - a[0].length);
  dictionary = { at: Date.now(), terms };
  return dictionary;
}

export async function resolveEntities(question: string): Promise<Resolved> {
  const { terms } = await loadDictionary();
  const found: Entity[] = [];
  const byId = new Set<string>();
  let rest = question;

  for (const [term, entities] of terms) {
    if (!rest.includes(term)) continue;
    for (const entity of entities) {
      if (term === entity.id) byId.add(entity.id);
      if (!found.some((f) => f.label === entity.label && f.id === entity.id)) {
        found.push(entity);
      }
    }
    rest = rest.replaceAll(term, " ");
  }

  const pick = (label: EntityLabel) => found.filter((e) => e.label === label);
  const result: Resolved = {
    students: pick("Student"),
    professors: pick("Professor"),
    courses: pick("Course"),
    topics: pick("ResearchTopic"),
    depts: pick("Department"),
    dorms: pick("Dorm"),
  };

  // 동명이인 좁히기: ① 학번/교번이 같이 적혀 있으면 그 사람 ② 학과가 적혀 있으면 그 학과 사람
  for (const key of ["students", "professors"] as const) {
    const people = result[key];
    if (people.length < 2) continue;

    const explicit = people.filter((p) => byId.has(p.id));
    if (explicit.length) {
      result[key] = people.filter(
        (p) => byId.has(p.id) || !explicit.some((x) => x.name === p.name),
      );
      continue;
    }
    const deptIds = new Set(result.depts.map((d) => d.id));
    const inDept = people.filter((p) => p.deptId && deptIds.has(p.deptId));
    if (inDept.length) result[key] = inDept;
  }

  return result;
}

export function flatten(resolved: Resolved): Entity[] {
  return Object.values(resolved).flat();
}

export const describe = (e: Entity) =>
  `${e.name}(${e.id}${e.deptName && e.label !== "Department" ? `, ${e.deptName}` : ""})`;
