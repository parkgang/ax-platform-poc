import {
  END,
  MessagesAnnotation,
  START,
  StateGraph,
} from "@langchain/langgraph";

import { AIMessage } from "@langchain/core/messages";
import { ChatOllama } from "@langchain/ollama";

// Ollama LLM
const model = new ChatOllama({
  model: "qwen3:4b",
  baseUrl: "http://localhost:11434",
});

// Mock 계약 데이터
const contracts = [
  {
    id: 1,
    company: "ABC 기업",
    amount: 10000000,
    status: "진행 중",
  },
  {
    id: 2,
    company: "DEF 기업",
    amount: 20000000,
    status: "완료",
  },
  {
    id: 3,
    company: "GHI 기업",
    amount: 15000000,
    status: "진행 중",
  },
];

// 1. Router Node
async function routerNode(state: typeof MessagesAnnotation.State) {
  return {};
}

// Router 조건 분기
function routeCondition(state: typeof MessagesAnnotation.State) {
  const lastMessage = state.messages.at(-1);

  const question =
    typeof lastMessage?.content === "string" ? lastMessage.content : "";

  if (question.includes("계약")) {
    return "contract";
  }

  return "chat";
}

// 2. 계약 조회 Node
async function contractNode(state: typeof MessagesAnnotation.State) {
  const lastMessage = state.messages.at(-1);

  const question =
    typeof lastMessage?.content === "string" ? lastMessage.content : "";

  let result = "";

  if (question.includes("건수")) {
    result = `전체 계약 건수는 ${contracts.length}건입니다.`;
  } else {
    const total = contracts.reduce((sum, contract) => sum + contract.amount, 0);

    result = `
전체 계약 현황입니다.

${contracts
  .map(
    (contract) =>
      `- ${contract.company}: ${contract.amount.toLocaleString()}원 (${contract.status})`,
  )
  .join("\n")}

전체 계약 금액: ${total.toLocaleString()}원
    `;
  }

  return {
    messages: [new AIMessage(result)],
  };
}

// 3. 일반 질문 Node
async function chatNode(state: typeof MessagesAnnotation.State) {
  const response = await model.invoke([
    {
      role: "system",
      content: "너는 친절한 AI 개발 도우미야. 한국어로 답변해.",
    },
    ...state.messages,
  ]);

  return {
    messages: [response],
  };
}

// Graph 구성
const graph = new StateGraph(MessagesAnnotation)
  .addNode("router", routerNode)
  .addNode("contract", contractNode)
  .addNode("chat", chatNode)

  .addEdge(START, "router")

  .addConditionalEdges("router", routeCondition, {
    contract: "contract",
    chat: "chat",
  })

  .addEdge("contract", END)
  .addEdge("chat", END)

  .compile();

export default graph;
