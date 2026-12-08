// 탐색 과정 기록: 어떤 저장소에 무엇을 물었고 무엇을 얻었는지 (화면 표시 + LLM 근거)

export type Tool =
  | "Cypher"
  | "SQL"
  | "Qdrant search"
  | "Qdrant scroll"
  | "Trino"
  | "계산";

export type Step = {
  node: string;
  tool: Tool;
  purpose: string;
  query: string;
  result: string;
};

const STORE: Record<Tool, string> = {
  Cypher: "온톨로지",
  SQL: "RDB",
  "Qdrant search": "PDF",
  "Qdrant scroll": "PDF",
  Trino: "Iceberg",
  계산: "계산",
};

export class Trace {
  steps: Step[] = [];
  /** 코드로 확정한 핵심 결론. LLM 은 이 문장을 그대로 전달한다 (작은 모델이 근거를 섞지 않게) */
  conclusions: string[] = [];
  /** 결론을 뒷받침하는 근거 (조회 원문, 규정 조항 등) */
  facts: string[] = [];

  conclude(line: string) {
    this.conclusions.push(line);
  }

  async step<T>(
    node: string,
    tool: Tool,
    purpose: string,
    query: string,
    run: () => Promise<T> | T,
    summarize: (value: T) => string,
  ): Promise<T> {
    const value = await run();
    this.steps.push({
      node,
      tool,
      purpose,
      query: query.replace(/\s+/g, " ").trim(),
      result: summarize(value),
    });
    return value;
  }

  fact(line: string) {
    this.facts.push(line);
  }

  /** 지나간 저장소 순서 (연속 중복 제거): 온톨로지 → RDB → PDF */
  path(): string {
    const stores = this.steps.map((s) => STORE[s.tool]);
    return stores.filter((s, i) => s !== stores[i - 1]).join(" → ");
  }

  toMarkdown(title: string): string {
    const lines = this.steps.map((s, i) => {
      const query =
        s.query.length > 220 ? `${s.query.slice(0, 220)} …` : s.query;
      return [
        `${i + 1}. **${s.purpose}** · \`${s.node}\` · ${STORE[s.tool]}(${s.tool})`,
        `   - 질의: \`${query}\``,
        `   - 결과: ${s.result}`,
      ].join("\n");
    });
    return [`🔎 **${title}** — ${this.path()}`, "", ...lines].join("\n");
  }
}

export const formatWon = (n: number) => `${n.toLocaleString("ko-KR")}원`;
