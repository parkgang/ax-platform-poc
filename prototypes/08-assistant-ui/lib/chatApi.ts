import { Client } from "@langchain/langgraph-sdk";

export const createClient = () => {
  return new Client({
    apiUrl:
      process.env.NEXT_PUBLIC_LANGGRAPH_API_URL ?? "http://localhost:2024",
  });
};
