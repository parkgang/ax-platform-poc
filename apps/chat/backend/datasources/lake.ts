// 데이터 레이크: Iceberg (공식 trino-client 로 Trino 경유 조회)
import { BasicAuth, Trino } from "trino-client";

import { config } from "./config";

let trino: Trino | undefined;

function getTrino() {
  trino ??= Trino.create({
    server: config.trinoUrl,
    catalog: "iceberg",
    auth: new BasicAuth(config.trinoUser),
  });
  return trino;
}

/**
 * trino-client 는 파라미터 바인딩을 지원하지 않는다.
 * 문자열 값은 반드시 이 함수로 감싸서 SQL 에 넣는다.
 */
export function literal(value: string): string {
  return `'${value.replaceAll("'", "''")}'`;
}

export async function trinoQuery<T extends Record<string, unknown>>(
  query: string,
): Promise<T[]> {
  const iterator = await getTrino().query(query);
  let columns: string[] = [];
  const rows: T[] = [];
  for await (const result of iterator) {
    if (result.error) {
      throw new Error(`Trino 오류: ${result.error.message}`);
    }
    if (result.columns) columns = result.columns.map((column) => column.name);
    for (const row of result.data ?? []) {
      rows.push(
        Object.fromEntries(columns.map((name, i) => [name, row[i]])) as T,
      );
    }
  }
  return rows;
}
