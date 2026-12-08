// 대학 AX 데이터 에이전트
//
//   START → router ─┬─ clarify ─────────────────────────→ END   (동명이인 되묻기)
//                   ├─ plan (온톨로지·RDB·PDF 를 오가며 탐색) → synthesize (LLM 답변) → END
//                   ├─ debug (/graph /sql /doc /lake: 저장소 단독 조회) → END
//                   └─ chat (일반 대화) → END
//
// 자세한 설계는 backend/README.md 참고
import {
  Annotation,
  END,
  MessagesAnnotation,
  START,
  StateGraph,
} from "@langchain/langgraph";

import { AIMessage } from "@langchain/core/messages";
import { ChatOllama } from "@langchain/ollama";

import { config } from "./datasources/config";
import { DEBUG_PREFIXES, type DebugRoute, runDebug } from "./debug";
import {
  describe,
  EMPTY_RESOLVED,
  type Entity,
  flatten,
  type Resolved,
  resolveEntities,
} from "./lib/entities";
import { asOfDate, currentTerm, parseTerm, termLabel } from "./lib/time";
import { Trace } from "./lib/trace";
import { choosePlan, findPlan } from "./plans";

const chatModel = new ChatOllama({
  model: config.chatModel,
  baseUrl: config.ollamaUrl,
});

const synthModel = new ChatOllama({
  model: config.synthModel,
  baseUrl: config.ollamaUrl,
  temperature: 0,
});

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

type Route = "plan" | "clarify" | "debug" | "chat";

type Pending = { question: string; candidates: Entity[] };

const AgentState = Annotation.Root({
  ...MessagesAnnotation.spec,
  route: Annotation<Route>,
  question: Annotation<string>,
  resolved: Annotation<Resolved>,
  planName: Annotation<string | undefined>,
  debugRoute: Annotation<DebugRoute | undefined>,
  /** 탐색으로 확정한 핵심 결론과 근거 (synthesize 의 입력) */
  conclusions: Annotation<string[]>,
  facts: Annotation<string[]>,
  /** 되묻기 중인 원래 질문과 후보. 다음 턴의 답변으로 이어받는다 */
  pending: Annotation<Pending | null>,
});

type State = typeof AgentState.State;

const lastUserText = (state: State) => {
  const last = state.messages.at(-1);
  return typeof last?.content === "string" ? last.content.trim() : "";
};

// ---------------------------------------------------------------------------
// 1. Router: entity_resolver + 조건별 계획 선택
// ---------------------------------------------------------------------------

/** 되묻기에 대한 답변에서 후보를 고른다: 학번 · 학과(약칭 포함) · '첫 번째' */
async function pickCandidate(reply: string, candidates: Entity[]) {
  const byId = candidates.filter((c) => reply.includes(c.id));
  if (byId.length === 1) return byId[0];

  const { depts } = await resolveEntities(reply);
  const byDept = candidates.filter((c) => depts.some((d) => d.id === c.deptId));
  if (byDept.length === 1) return byDept[0];

  if (/첫|1\s*번|앞/.test(reply)) return candidates[0];
  if (/두|2\s*번|뒤/.test(reply)) return candidates[1];
  return undefined;
}

async function routerNode(state: State): Promise<Partial<State>> {
  let question = lastUserText(state);

  // 테스트용 접두어: 저장소 단독 조회
  const prefix = question.split(/\s+/, 1)[0];
  if (prefix in DEBUG_PREFIXES) {
    const target = DEBUG_PREFIXES[prefix];
    question = question.slice(prefix.length).trim();
    const resolved = await resolveEntities(question);
    return {
      route: target === "chat" ? "chat" : "debug",
      debugRoute: target === "chat" ? undefined : target,
      question,
      resolved,
      pending: null,
    };
  }

  // 되묻기 답변이면 원래 질문에 고른 사람의 ID 를 붙여 다시 해석한다
  if (state.pending) {
    const chosen = await pickCandidate(question, state.pending.candidates);
    if (chosen) question = `${state.pending.question} (${chosen.id})`;
  }

  const resolved = await resolveEntities(question);
  const plan = choosePlan(question, resolved);
  if (!plan) {
    return { route: "chat", question, resolved, pending: null };
  }

  if (plan.needsStudent && resolved.students.length > 1) {
    return {
      route: "clarify",
      question,
      resolved,
      planName: plan.name,
      pending: { question, candidates: resolved.students },
    };
  }

  return {
    route: "plan",
    question,
    resolved,
    planName: plan.name,
    pending: null,
  };
}

// ---------------------------------------------------------------------------
// 2. Clarify: 동명이인 되묻기 (다음 턴에서 router 가 이어받는다)
// ---------------------------------------------------------------------------

async function clarifyNode(state: State): Promise<Partial<State>> {
  const candidates = state.pending?.candidates ?? [];
  const name = candidates[0]?.name ?? "";
  const options = candidates
    .map((c) => `**${c.deptName}(${c.id})**`)
    .join(", ");
  return {
    messages: [
      new AIMessage(
        `${name} 학생이 ${candidates.length}명입니다. ${options} 중 누구인가요?\n\n` +
          `학과나 학번으로 답해 주세요. (예: "${candidates[0]?.deptName}")`,
      ),
    ],
  };
}

// ---------------------------------------------------------------------------
// 3. Plan: 정해진 탐색 계획 실행 (온톨로지 · RDB · PDF 를 오간다)
// ---------------------------------------------------------------------------

async function planNode(state: State): Promise<Partial<State>> {
  const plan = findPlan(state.planName ?? "");
  if (!plan) return { conclusions: [], facts: [] };

  const trace = new Trace();
  const r = state.resolved ?? EMPTY_RESOLVED;
  const term = parseTerm(state.question);

  try {
    await plan.run({ question: state.question, r, term, trace });
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return {
      conclusions: [],
      facts: [],
      messages: [
        new AIMessage(
          `${trace.toMarkdown(plan.title)}\n\n⚠️ 탐색 중 오류: ${message}`,
        ),
      ],
    };
  }

  const found = flatten(r)
    .filter((e) => e.label !== "Department")
    .map(describe)
    .join(", ");
  const header = [
    `기준일 ${asOfDate()} (현재 ${termLabel(currentTerm())})`,
    found ? `인식한 엔티티: ${found}` : "",
    term ? `질문 속 학기: ${termLabel(term)}` : "",
  ]
    .filter(Boolean)
    .join(" · ");

  return {
    conclusions: trace.conclusions,
    facts: trace.facts,
    messages: [new AIMessage(`${trace.toMarkdown(plan.title)}\n\n_${header}_`)],
  };
}

function afterPlan(state: State) {
  return state.conclusions?.length || state.facts?.length ? "synthesize" : END;
}

// ---------------------------------------------------------------------------
// 4. Synthesize: 근거(facts)만으로 LLM 이 답을 쓴다
// ---------------------------------------------------------------------------

const SYNTH_SYSTEM = `너는 대학 행정 데이터 도우미다. 주어진 자료만 근거로 질문에 한국어 존댓말로 답한다.
규칙:
- [핵심 결론]이 있으면 그 내용을 빠짐없이, 같은 의미로 전달한다. 순서대로 자연스러운 문장으로 다듬기만 한다.
- 사람 이름, 숫자, 날짜, 금액은 자료에 적힌 그대로 쓴다. 이름을 서로 바꾸거나 값을 더하고 빼는 새 계산을 하지 않는다.
- [근거]는 결론을 설명할 때 필요한 만큼만 짧게 인용한다. 규정 조항 번호가 있으면 함께 적는다.
- [핵심 결론]이 없으면 [근거]에서 질문에 맞는 내용만 골라 답한다. 자료에 없는 내용은 추측하지 말고 확인되지 않았다고 말한다.
- 2~5문장으로 답한다. 목록이 필요하면 짧은 글머리표를 써도 된다.`;

const SYNTH_SYSTEM_SEARCH = `너는 대학 행정 데이터 도우미다. 참고 문서만 근거로 질문에 한국어 존댓말로 답한다.
규칙:
- 참고 문서에서 질문에 맞는 조항 하나를 골라 답하고, 끝에 그 조항이 실린 문서 이름과 조항 번호를 괄호로 적는다. 조항 번호는 답의 근거가 된 문장 바로 앞에 적힌 "제○조"를 그대로 옮긴다.
- 숫자와 날짜는 문서에 적힌 그대로 쓴다. 문서에 없는 내용은 추측하지 말고 확인되지 않았다고 말한다.
- 바로 답부터 시작한다. 2~3문장.`;

async function synthesizeNode(state: State): Promise<Partial<State>> {
  const hasConclusions = state.conclusions.length > 0;
  const input = [
    `질문: ${state.question}`,
    ...(hasConclusions
      ? [`기준일: ${asOfDate()} (현재 ${termLabel(currentTerm())})`]
      : []),
    "",
    ...(hasConclusions
      ? ["[핵심 결론]", ...state.conclusions.map((c) => `- ${c}`), ""]
      : []),
    hasConclusions ? "[근거]" : "참고 문서:",
    ...state.facts.map((f) => (f.startsWith("-") ? f : `- ${f}`)),
  ].join("\n");

  try {
    // 검증을 통과한 답만 내보내려고 토큰 스트리밍은 끈다 (탐색 과정 메시지는 먼저 표시된다)
    const response = await synthModel.invoke(
      [
        {
          role: "system",
          content: hasConclusions ? SYNTH_SYSTEM : SYNTH_SYSTEM_SEARCH,
        },
        { role: "user", content: input },
      ],
      { tags: ["nostream"] },
    );
    // 작은 모델이 붙이는 "답변:" 머리말 제거
    if (typeof response.content === "string") {
      response.content = response.content
        .replace(/^\s*(답변|답)\s*[:：]\s*/, "")
        .trim();
    }
    const problem = groundingProblem(String(response.content), state);
    if (problem && hasConclusions) {
      return {
        messages: [
          new AIMessage(
            `${politeAnswer(state.conclusions)}\n\n` +
              `_LLM 답변이 조회 결과와 달라(${problem}) 확정된 결론으로 답했습니다._`,
          ),
        ],
      };
    }
    return { messages: [response] };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return {
      messages: [
        new AIMessage(
          `LLM 답변 생성에 실패해서 조회 결과를 그대로 보여드립니다. (${message})\n\n` +
            [...state.conclusions, ...state.facts]
              .map((f) => (f.startsWith("-") ? f : `- ${f}`))
              .join("\n"),
        ),
      ],
    };
  }
}

/** 숫자 4자리 이상(또는 쉼표 포함)만 비교한다. 날짜의 연도, 금액이 여기에 해당한다 */
const bigNumbers = (text: string) =>
  (text.match(/\d[\d,]*/g) ?? [])
    .map((n) => n.replaceAll(",", ""))
    .filter((n) => n.length >= 4);

/**
 * 숫자 근거 검사: ① 답에 자료에 없는 숫자가 나오면 안 된다 ② 첫 결론의 금액은 답에 있어야 한다.
 * 작은 LLM 이 금액을 다시 더해 틀리는 경우를 잡는다.
 */
function groundingProblem(answer: string, state: State): string | undefined {
  const source = [state.question, ...state.conclusions, ...state.facts]
    .join(" ")
    .replaceAll(",", "");
  const invented = bigNumbers(answer).filter((n) => !source.includes(n));
  if (invented.length) return `자료에 없는 숫자 ${invented.join(", ")}`;

  const said = new Set(bigNumbers(answer).map((n) => n.replace(/^-/, "")));
  // 첫 결론의 첫 문장(핵심 답)에 나온 금액
  const headline = state.conclusions[0]?.split(/(?<=다\.)\s/)[0] ?? "";
  const required = (headline.match(/-?[\d,]+원/g) ?? [])
    .map((n) => n.replaceAll(/[,원-]/g, ""))
    .filter((n) => n.length >= 4);
  const missing = required.filter((n) => !said.has(n));
  if (missing.length) return `결론의 금액 ${missing.join(", ")} 누락`;
  return undefined;
}

/** 결론 문장(평서형)을 존댓말 답변으로 */
const POLITE: [RegExp, string][] = [
  [/되었다(?=[.)\s]|$)/g, "되었습니다"],
  [/했다(?=[.)\s]|$)/g, "했습니다"],
  [/이다(?=[.)\s(]|$)/g, "입니다"],
  [/없다(?=[.)\s]|$)/g, "없습니다"],
  [/있다(?=[.)\s]|$)/g, "있습니다"],
  [/한다(?=[.)\s]|$)/g, "합니다"],
  [/맞다(?=[.)\s]|$)/g, "맞습니다"],
];

function politeAnswer(conclusions: string[]) {
  return conclusions
    .map((c) => POLITE.reduce((text, [re, to]) => text.replace(re, to), c))
    .map((c) => `- ${c}`)
    .join("\n");
}

// ---------------------------------------------------------------------------
// 5. Debug / Chat
// ---------------------------------------------------------------------------

async function debugNode(state: State): Promise<Partial<State>> {
  let body: string;
  try {
    body = await runDebug(
      state.debugRoute ?? "vector",
      state.question,
      flatten(state.resolved ?? EMPTY_RESOLVED),
    );
  } catch (error) {
    // 저장소 하나가 내려가도(예: Trino OOM) 그래프 실행 전체를 멈추지 않는다.
    // trino-client(axios)는 연결 거부 시 message가 "Error"뿐이라 code를 먼저 본다.
    const e = error as { message?: string; code?: string };
    body = `조회에 실패했습니다: ${e.code ?? e.message ?? String(error)}`;
  }
  return { messages: [new AIMessage(`\`[${state.debugRoute}]\`\n\n${body}`)] };
}

async function chatNode(state: State): Promise<Partial<State>> {
  const response = await chatModel.invoke([
    {
      role: "system",
      content:
        "너는 대학 행정 데이터 도우미야. 한국어로 답변해. " +
        "학생·교수·과목 이름이나 규정에 대해 물으면 구체적인 이름을 넣어 다시 질문해 달라고 안내해.",
    },
    ...state.messages.slice(-10),
  ]);
  return { messages: [response] };
}

// ---------------------------------------------------------------------------
// Graph 구성
// ---------------------------------------------------------------------------

const graph = new StateGraph(AgentState)
  .addNode("router", routerNode)
  .addNode("clarify", clarifyNode)
  .addNode("plan", planNode)
  .addNode("synthesize", synthesizeNode)
  .addNode("debug", debugNode)
  .addNode("chat", chatNode)

  .addEdge(START, "router")
  .addConditionalEdges("router", (state: State) => state.route, {
    plan: "plan",
    clarify: "clarify",
    debug: "debug",
    chat: "chat",
  })
  .addConditionalEdges("plan", afterPlan, {
    synthesize: "synthesize",
    [END]: END,
  })

  .addEdge("clarify", END)
  .addEdge("synthesize", END)
  .addEdge("debug", END)
  .addEdge("chat", END)

  .compile();

export default graph;
