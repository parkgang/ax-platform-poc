from neo4j import GraphDatabase

driver = GraphDatabase.driver(
    "bolt://neo4j:7687", auth=("neo4j", "password123")
)


driver = GraphDatabase.driver(URI, auth=(USERNAME, PASSWORD))

queries = {
    "Node Counts": """
        MATCH (n)
        RETURN labels(n) AS type, count(*) AS count
    """,
    "Relationship Counts": """
        MATCH ()-[r]->()
        RETURN type(r) AS relationship, count(*) AS count
    """,
    "Ontology Structure": """
        MATCH (a)-[r]->(b)
        RETURN
            labels(a) AS source_type,
            a.name AS source,
            type(r) AS relationship,
            labels(b) AS target_type,
            b.name AS target
        ORDER BY source
    """,
    "Data Engineer Skills": """
        MATCH
            (j:Job {name: '데이터 엔지니어'})
            -[:REQUIRES]->(s:Skill)

        RETURN s.name AS skill
    """,
}

with driver.session() as session:

    for title, query in queries.items():

        print(f"\n===== {title} =====")

        result = session.run(query)

        for record in result:
            print(record.data())

driver.close()
