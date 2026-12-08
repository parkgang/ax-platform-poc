// RDB: postgres_consumer (node-postgres)
import pg from "pg";

import { config } from "./config";

// DATE 컬럼은 JS Date(타임존 변환) 대신 'YYYY-MM-DD' 문자열 그대로 받는다
pg.types.setTypeParser(pg.types.builtins.DATE, (value) => value);
// bigint(count(*), sum) 는 기본이 문자열이라 숫자로 바꾼다 (이 데이터 규모에서는 안전)
pg.types.setTypeParser(pg.types.builtins.INT8, (value) => Number(value));
pg.types.setTypeParser(pg.types.builtins.NUMERIC, (value) => Number(value));

let pool: pg.Pool | undefined;

function getPool() {
  pool ??= new pg.Pool({ connectionString: config.postgresUrl });
  return pool;
}

/** 파라미터 바인딩($1, $2 …)으로 조회한다. 값은 문자열에 이어 붙이지 않는다. */
export async function sql<T extends Record<string, unknown>>(
  text: string,
  params: unknown[] = [],
): Promise<T[]> {
  const result = await getPool().query<T>(text, params);
  return result.rows;
}

export async function closeRdb() {
  await pool?.end();
  pool = undefined;
}
