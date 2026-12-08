from pathlib import Path

from neo4j import GraphDatabase

URI = "bolt://neo4j:7687"
USERNAME = "neo4j"
PASSWORD = "password123"

# 대학교 데모 시드 (노드 175개, 관계 399개). 한 줄에 Cypher 문 하나, ';' 로 끝남
UNIVERSITY_SEED = Path(__file__).parent / "seed" / "university.cypher"

driver = GraphDatabase.driver(URI, auth=(USERNAME, PASSWORD))


def init_ontology(tx):

    # 기업
    tx.run("""
        MERGE (:Company {name: '네이버'})
        MERGE (:Company {name: '카카오'})
    """)

    # 직무
    tx.run("""
        MERGE (:Job {name: '백엔드 개발자'})
        MERGE (:Job {name: '데이터 엔지니어'})
    """)

    # 기술
    tx.run("""
        UNWIND [
            'Java',
            'Spring Boot',
            'Python',
            'SQL',
            'PostgreSQL',
            'Apache Airflow'
        ] AS skill

        MERGE (:Skill {name: skill})
    """)

    # 교육 과정
    tx.run("""
        MERGE (:Course {
            name: 'Spring Boot 실무 과정'
        })

        MERGE (:Course {
            name: 'Python 데이터 엔지니어링 과정'
        })

        MERGE (:Course {
            name: '데이터 파이프라인 구축 과정'
        })
    """)

    # 기업과 직무
    tx.run("""
        MATCH (c:Company {name: '네이버'})
        MATCH (j:Job {name: '백엔드 개발자'})
        MERGE (c)-[:HAS_ROLE]->(j)
    """)

    tx.run("""
        MATCH (c:Company {name: '네이버'})
        MATCH (j:Job {name: '데이터 엔지니어'})
        MERGE (c)-[:HAS_ROLE]->(j)
    """)

    # 직무와 기술
    tx.run("""
        MATCH (j:Job {name: '백엔드 개발자'})
        MATCH (s:Skill)

        WHERE s.name IN [
            'Java',
            'Spring Boot',
            'PostgreSQL'
        ]

        MERGE (j)-[:REQUIRES]->(s)
    """)

    tx.run("""
        MATCH (j:Job {name: '데이터 엔지니어'})
        MATCH (s:Skill)

        WHERE s.name IN [
            'Python',
            'SQL',
            'PostgreSQL',
            'Apache Airflow'
        ]

        MERGE (j)-[:REQUIRES]->(s)
    """)

    # 교육 과정과 기술
    tx.run("""
        MATCH (c:Course {
            name: 'Spring Boot 실무 과정'
        })
        MATCH (s:Skill {
            name: 'Spring Boot'
        })

        MERGE (c)-[:TEACHES]->(s)
    """)

    tx.run("""
        MATCH (c:Course {
            name: 'Python 데이터 엔지니어링 과정'
        })
        MATCH (s:Skill)

        WHERE s.name IN ['Python', 'SQL']

        MERGE (c)-[:TEACHES]->(s)
    """)

    tx.run("""
        MATCH (c:Course {
            name: '데이터 파이프라인 구축 과정'
        })
        MATCH (s:Skill)

        WHERE s.name IN [
            'PostgreSQL',
            'Apache Airflow'
        ]

        MERGE (c)-[:TEACHES]->(s)
    """)


def load_cypher_file(tx, path: Path):

    # '//' 주석과 빈 줄을 건너뛰고 ';' 단위로 실행 (모두 MERGE 라서 반복 실행해도 중복 없음)
    statements = [
        line.strip().rstrip(";")
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("//")
    ]

    for statement in statements:
        tx.run(statement)

    return len(statements)


with driver.session() as session:
    session.execute_write(init_ontology)

    # 기존 직무/기술 예제는 FastAPI(/ask 등)가 사용하므로 그대로 두고, 대학교 데이터를 함께 적재
    count = session.execute_write(load_cypher_file, UNIVERSITY_SEED)
    print(f"University seed loaded: {count} statements")

driver.close()

print("Ontology initialization completed!")
