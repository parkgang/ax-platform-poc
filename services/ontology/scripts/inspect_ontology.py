"""온톨로지 적재 결과 점검: 라벨별 노드 수, 관계 타입별 개수, 출처(source)별 관계 수.

실행 (호스트에서): NEO4J_URI=bolt://localhost:7687 python scripts/inspect_ontology.py
"""

import os

from neo4j import GraphDatabase

URI = os.getenv("NEO4J_URI", "bolt://neo4j:7687")
USERNAME = os.getenv("NEO4J_USER", "neo4j")
PASSWORD = os.getenv("NEO4J_PASSWORD", "password123")

queries = {
    "Node Counts": """
        MATCH (n)
        RETURN labels(n) AS label, count(*) AS count
        ORDER BY label
    """,
    "Relationship Counts": """
        MATCH ()-[r]->()
        RETURN type(r) AS relationship, count(*) AS count
        ORDER BY relationship
    """,
    "Relationship Sources": """
        MATCH ()-[r]->()
        RETURN r.source AS source, count(*) AS count
        ORDER BY source
    """,
    "Nodes Without id": """
        MATCH (n)
        WHERE n.id IS NULL
        RETURN labels(n) AS label, n.name AS name
    """,
}

driver = GraphDatabase.driver(URI, auth=(USERNAME, PASSWORD))

with driver.session() as session:
    for title, query in queries.items():
        print(f"\n===== {title} =====")
        for record in session.run(query):
            print(record.data())

driver.close()
