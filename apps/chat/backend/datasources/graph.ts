// 온톨로지: Neo4j (공식 neo4j-driver)
import neo4j, { type Driver } from "neo4j-driver";

import { config } from "./config";

let driver: Driver | undefined;

function getDriver() {
  driver ??= neo4j.driver(
    config.neo4jUri,
    neo4j.auth.basic(config.neo4jUser, config.neo4jPassword),
    // Neo4j Integer 대신 JS number 로 받는다 (이 데이터의 정수는 모두 작다)
    { disableLosslessIntegers: true },
  );
  return driver;
}

/** 읽기 전용 트랜잭션으로 Cypher 를 실행한다. 값은 반드시 params 로 넘긴다. */
export async function cypher<T extends Record<string, unknown>>(
  query: string,
  params: Record<string, unknown> = {},
): Promise<T[]> {
  const { records } = await getDriver().executeQuery(query, params, {
    routing: neo4j.routing.READ,
  });
  return records.map((record) => record.toObject() as T);
}

export async function closeGraph() {
  await driver?.close();
  driver = undefined;
}
