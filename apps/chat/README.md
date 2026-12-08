This is the [assistant-ui](https://github.com/assistant-ui/assistant-ui) starter project.

## Getting Started

First, add your OpenAI API key to `.env.local` file:

```
OPENAI_API_KEY=sk-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

개발 서버 시작:

```bash
# Next.js
# http://localhost:3000
npm run dev

# Lang Graph
# https://smith.langchain.com/studio?baseUrl=http://localhost:2024
npx @langchain/langgraph-cli dev
```

You can start editing the page by modifying `app/page.tsx`. The page auto-updates as you edit the file.
