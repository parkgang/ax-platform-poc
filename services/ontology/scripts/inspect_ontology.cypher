// Neo4j Browser 에 붙여 넣어 쓰는 점검 쿼리 모음 (대학교 그래프)

// 라벨별 노드 수 (기대: 175개)
MATCH (n)
RETURN labels(n) AS label, count(n) AS count
ORDER BY label;

// 관계 타입별 개수 (기대: 399개)
MATCH ()-[r]->()
RETURN type(r) AS relationship, count(r) AS count
ORDER BY relationship;

// 출처별 관계 수: RDB / PDF(연구실적서)
MATCH ()-[r]->()
RETURN r.source AS source, count(r) AS count;

// 학생 → 지도교수 → 학과
MATCH (s:Student)-[:ADVISED_BY]->(p:Professor)-[:BELONGS_TO]->(d:Department)
RETURN s.id, s.name, p.name AS advisor, d.name AS dept
ORDER BY s.id;

// 공동연구 (연구실적서 PDF 유래)
MATCH (a:Professor)-[:COLLABORATES_WITH]->(b:Professor)
RETURN a.name, b.name;

// 선수과목 체인
MATCH path = (:Course)-[:PREREQUISITE_OF*]->(:Course)
RETURN path;

// 학생이 들은 분반과 담당 교수
MATCH (s:Student {id: 'S2023001'})-[:ENROLLED_IN]->(o:Offering)-[:OFFERING_OF]->(c:Course),
      (p:Professor)-[:TEACHES]->(o)
RETURN o.id, c.name, p.name;

// 무결성: id 또는 name 이 없는 노드 (기대: 0건)
MATCH (n)
WHERE n.id IS NULL OR n.name IS NULL
RETURN labels(n), n;

// 무결성: 관계가 없는 노드
MATCH (n)
WHERE NOT (n)--()
RETURN labels(n), n.id, n.name;
