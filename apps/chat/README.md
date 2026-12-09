# Chat (Next.js + LangGraph)

AX 플랫폼 질의응답 채팅 앱입니다. 화면은 [assistant-ui](https://github.com/assistant-ui/assistant-ui) 로 만들고, 답변은 같은 폴더의 LangGraph 에이전트(`backend/`)가 온톨로지·RDB·PDF·데이터 레이크를 조회해서 만듭니다.

```text
브라우저 ──> Next.js (http://localhost:3000) ──LangGraph SDK──> LangGraph dev 서버 (http://localhost:2024)
              components/MyAssistant.tsx                        backend/agent.ts ─> Neo4j · Postgres · Qdrant · Trino · Ollama
```

에이전트 설계(라우팅, 탐색 계획, 답변 검증, 데모 질문과 기대 답)는 [backend/README.md](backend/README.md) 를 보세요.

## 1. 준비

- Node.js 26.14 이상 (`.nvmrc`) — `nvm install && nvm use`
- 루트에서 `make up` 으로 데이터 플랫폼이 떠 있어야 합니다 ([루트 README](../../README.md))
- 호스트 Ollama 에 `bge-m3`, `qwen2.5:3b`

```bash
npm install
cp .env.example .env
```

`.env` 는 LangGraph 서버(`langgraph.json` 의 `env`)와 Next.js 가 함께 읽습니다. 데이터소스 기본값이 로컬 compose 기준이라 보통 바꿀 필요가 없습니다.

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `NEXT_PUBLIC_LANGGRAPH_API_URL` | `http://localhost:2024` | 채팅 UI 가 붙을 LangGraph 서버 |
| `CONSUMER_DATABASE_URL`, `NEO4J_*`, `QDRANT_*`, `TRINO_URL`, `OLLAMA_BASE_URL` | 로컬 compose 주소 | `backend/datasources/config.ts` |
| `EMBEDDING_MODEL` / `CHAT_MODEL` / `SYNTH_MODEL` | `bge-m3` / `qwen2.5:3b` / `qwen2.5:3b` | 임베딩은 PDF 파이프라인과 같은 모델이어야 함 |
| `AS_OF_DATE` | `.env.example` 에 `2026-12-08` | 근속·"이번 학기" 계산 기준일. 비우면 오늘. 데모 질문의 기대 답은 2026-12-08 기준 |

## 2. 실행

```bash
# 터미널 1: LangGraph 에이전트 (코드 바꾸면 자동 재시작)
npx @langchain/langgraph-cli dev --no-browser
# Studio: https://smith.langchain.com/studio?baseUrl=http://localhost:2024

# 터미널 2: 채팅 UI
npm run dev        # http://localhost:3000
```

기타 스크립트: `npm run build` / `npm run start` / `npm run lint` (oxlint + oxfmt) / `npm run format:fix`

## 3. 구조

```text
apps/chat/
├── app/
│   ├── page.tsx                  # <MyAssistant /> 렌더링
│   └── layout.tsx, globals.css
├── components/
│   ├── MyAssistant.tsx           # LangGraph 런타임 연결 (assistantId "agent")
│   └── assistant-ui/elements/    # Thread, ThreadList, exploration-trace(탐색 경로 카드) 등
├── lib/chatApi.ts                # LangGraph SDK 클라이언트
├── backend/                      # LangGraph 에이전트 → backend/README.md
├── langgraph.json                # graph "agent" = backend/agent.ts
└── .agents/skills, .claude/skills  # assistant-ui 코딩 에이전트용 스킬 (앱 동작과 무관)
```
