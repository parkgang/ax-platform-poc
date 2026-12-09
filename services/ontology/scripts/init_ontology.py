"""대학교 온톨로지 시드를 Neo4j 에 적재한다 (ontology-init 컨테이너).

seed/university.cypher: 노드 175개, 관계 399개. 한 줄에 Cypher 문 하나, ';' 로 끝난다.
모두 MERGE 라서 반복 실행해도 중복이 생기지 않는다.
"""

import os
from pathlib import Path

from neo4j import GraphDatabase

URI = os.getenv("NEO4J_URI", "bolt://neo4j:7687")
USERNAME = os.getenv("NEO4J_USER", "neo4j")
PASSWORD = os.getenv("NEO4J_PASSWORD", "password123")

UNIVERSITY_SEED = Path(__file__).parent / "seed" / "university.cypher"


def load_cypher_file(tx, path: Path):

    # '//' 주석과 빈 줄을 건너뛰고 ';' 단위로 실행
    statements = [
        line.strip().rstrip(";")
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("//")
    ]

    for statement in statements:
        tx.run(statement)

    return len(statements)


driver = GraphDatabase.driver(URI, auth=(USERNAME, PASSWORD))

with driver.session() as session:
    count = session.execute_write(load_cypher_file, UNIVERSITY_SEED)
    print(f"University seed loaded: {count} statements")

driver.close()

print("Ontology initialization completed!")
