-- 전체 노드 조회
MATCH (n)
RETURN n

-- 전체 관계 조회
MATCH (a)-[r]->(b)
RETURN a, r, b

-- 노드 개수 확인
MATCH (n)
RETURN labels(n) AS label, count(n) AS count
ORDER BY label

-- 관계 개수 확인
MATCH ()-[r]->()
RETURN type(r) AS relationship, count(r) AS count
ORDER BY relationship

-- 기업과 직무 관계 확인
MATCH (c:Company {name: '네이버'})-[:HAS_ROLE]->(j:Job)
RETURN c.name AS company, j.name AS job

-- 직무별 요구 기술 확인
-- 백엔드 개발자에게 필요한 기술:
MATCH (j:Job {name: '백엔드 개발자'})-[:REQUIRES]->(s:Skill)
RETURN j.name AS job, collect(s.name) AS skills
-- 데이터 엔지니어에게 필요한 기술:
MATCH (j:Job {name: '데이터 엔지니어'})-[:REQUIRES]->(s:Skill)
RETURN j.name AS job, collect(s.name) AS skills

-- 기술을 가르치는 교육 과정 확인
-- Python을 가르치는 교육 과정:
MATCH (c:Course)-[:TEACHES]->(s:Skill {name: 'Python'})
RETURN c.name AS course, s.name AS skill
-- PostgreSQL을 가르치는 교육 과정:
MATCH (c:Course)-[:TEACHES]->(s:Skill {name: 'PostgreSQL'})
RETURN c.name AS course, s.name AS skill

-- 직무와 교육 과정 연결하기 (중요)
-- 데이터 엔지니어가 필요한 기술을 교육하는 과정 찾기
MATCH (j:Job {name: '데이터 엔지니어'})-[:REQUIRES]->(s:Skill)<-[:TEACHES]-(c:Course)
RETURN
    j.name AS job,
    s.name AS required_skill,
    c.name AS recommended_course
ORDER BY required_skill

-- 기술 간 연관 관계 확인
-- 현재 초기 데이터에는 RELATED_TO 관계가 없으므로 결과가 없을 수 있어.
MATCH (s1:Skill)-[r:RELATED_TO]->(s2:Skill)
RETURN s1.name, type(r), s2.name

-- 데이터 무결성 검증
-- 존재하지 않는 노드를 참조하는 관계가 있는지 확인:
MATCH (a)-[r]->(b)
WHERE a IS NULL OR b IS NULL
RETURN a, r, b
-- 필수 속성인 name이 누락된 노드 확인:
MATCH (n)
WHERE n.name IS NULL
RETURN labels(n), n