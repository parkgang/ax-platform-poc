from neo4j import GraphDatabase

URI = "bolt://neo4j:7687"
USERNAME = "neo4j"
PASSWORD = "password123"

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


with driver.session() as session:
    session.execute_write(init_ontology)

driver.close()

print("Ontology initialization completed!")
