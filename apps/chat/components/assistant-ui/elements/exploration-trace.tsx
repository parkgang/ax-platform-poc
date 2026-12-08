"use client";

// 에이전트 탐색 과정(온톨로지 → RDB → PDF ...)을 채팅 메시지 안에서 보여준다.
//
// 백엔드 plan 노드가 Trace.toMarkdown() 으로 보내는 텍스트를 해석한다:
//
//   🔎 **{title}** — 온톨로지 → RDB → PDF
//
//   1. **{purpose}** · `{node}` · {store}({tool})
//      - 질의: `{query}`
//      - 결과: {result}
//
//   _기준일 ..._            ← 나머지는 일반 Markdown 으로 렌더링
import {
  ArrowRightIcon,
  CalculatorIcon,
  ChevronRightIcon,
  DatabaseIcon,
  FileTextIcon,
  LayersIcon,
  type LucideIcon,
  NetworkIcon,
  SearchIcon,
} from "lucide-react";
import { type FC, useState } from "react";

import { cn } from "@/lib/utils";

import {
  CollapsibleContent,
  CollapsibleRoot,
  CollapsibleTrigger,
} from "./collapsible-root";
import { collapsePanel, mono } from "./surfaces";
import { ToolCall } from "./tool-call";

// ---------------------------------------------------------------------------
// 파싱
// ---------------------------------------------------------------------------

export type ExplorationStep = {
  purpose: string;
  node: string;
  store: string;
  tool: string;
  query: string;
  result: string;
};

export type ExplorationTraceData = {
  title: string;
  /** 지나간 저장소 순서 (연속 중복 제거) */
  path: string[];
  steps: ExplorationStep[];
  /** 탐색 블록 뒤에 이어지는 Markdown (기준일, 오류 안내 등) */
  rest: string;
};

const HEAD = /^🔎 \*\*(.+?)\*\* — ?(.*)$/;
const STEP = /^\d+\. \*\*(.+?)\*\* · `([^`]*)` · (.+?)\((.+)\)\s*$/;
const QUERY = /^\s+- 질의: `?(.*?)`?\s*$/;
const RESULT = /^\s+- 결과: ?(.*)$/;

export function parseExplorationTrace(
  text: string,
): ExplorationTraceData | null {
  const lines = text.trimStart().split("\n");
  const head = HEAD.exec(lines[0] ?? "");
  if (!head) return null;

  const steps: ExplorationStep[] = [];
  let field: "query" | "result" | undefined;
  let i = 1;
  for (; i < lines.length; i++) {
    const line = lines[i];
    const step = STEP.exec(line);
    if (step) {
      steps.push({
        purpose: step[1],
        node: step[2],
        store: step[3].trim(),
        tool: step[4],
        query: "",
        result: "",
      });
      field = undefined;
      continue;
    }
    const current = steps.at(-1);
    if (!line.trim()) {
      field = undefined;
      continue;
    }
    if (!current) break;
    const query = QUERY.exec(line);
    if (query) {
      current.query = query[1];
      field = "query";
      continue;
    }
    const result = RESULT.exec(line);
    if (result) {
      current.result = result[1];
      field = "result";
      continue;
    }
    // 여러 줄 결과는 들여쓰기된 채로 이어진다
    if (field && /^\s{2,}/.test(line)) {
      current[field] += `\n${line.trim()}`;
      continue;
    }
    break;
  }

  const path = head[2]
    .split("→")
    .map((s) => s.trim())
    .filter(Boolean);

  return {
    title: head[1],
    path: path.length ? path : dedupe(steps.map((s) => s.store)),
    steps,
    rest: lines.slice(i).join("\n").trim(),
  };
}

/** MarkdownText preprocess 용: 탐색 블록을 떼고 나머지만 남긴다 */
export const stripExplorationTrace = (text: string) =>
  parseExplorationTrace(text)?.rest ?? text;

const dedupe = (stores: string[]) =>
  stores.filter((s, i) => s !== stores[i - 1]);

// ---------------------------------------------------------------------------
// 저장소 표시
// ---------------------------------------------------------------------------

const STORES: Record<string, { icon: LucideIcon; tone: string }> = {
  온톨로지: {
    icon: NetworkIcon,
    tone: "bg-violet-500/10 text-violet-700 dark:text-violet-300",
  },
  RDB: {
    icon: DatabaseIcon,
    tone: "bg-blue-500/10 text-blue-700 dark:text-blue-300",
  },
  PDF: {
    icon: FileTextIcon,
    tone: "bg-amber-500/10 text-amber-700 dark:text-amber-300",
  },
  Iceberg: {
    icon: LayersIcon,
    tone: "bg-cyan-500/10 text-cyan-700 dark:text-cyan-300",
  },
  계산: {
    icon: CalculatorIcon,
    tone: "bg-foreground/[0.06] text-foreground/70",
  },
};

const storeOf = (store: string) =>
  STORES[store] ?? {
    icon: SearchIcon,
    tone: "bg-foreground/[0.06] text-foreground/70",
  };

const StoreChip: FC<{ store: string; className?: string }> = ({
  store,
  className,
}) => {
  const { icon: Icon, tone } = storeOf(store);
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11.5px] font-medium",
        tone,
        className,
      )}
    >
      <Icon aria-hidden className="size-3" />
      {store}
    </span>
  );
};

export const ExplorationPath: FC<{ path: string[]; className?: string }> = ({
  path,
  className,
}) => (
  <ol
    aria-label="탐색 경로"
    className={cn("flex flex-wrap items-center gap-1", className)}
  >
    {path.map((store, i) => (
      <li key={`${store}-${i}`} className="flex items-center gap-1">
        {i > 0 && (
          <ArrowRightIcon
            aria-hidden
            className="text-muted-foreground/60 size-3"
          />
        )}
        <StoreChip store={store} />
      </li>
    ))}
  </ol>
);

// ---------------------------------------------------------------------------
// 컴포넌트
// ---------------------------------------------------------------------------

const ExplorationStepItem: FC<{ step: ExplorationStep; index: number }> = ({
  step,
  index,
}) => {
  const [open, setOpen] = useState(false);
  return (
    <li className="flex items-start gap-2">
      <span
        className={cn(
          mono,
          "text-muted-foreground w-4 shrink-0 pt-[7px] text-end tabular-nums",
        )}
      >
        {index + 1}
      </span>
      <ToolCall
        className="max-w-none min-w-0 flex-1"
        label={step.purpose}
        activeLabel={step.purpose}
        query={
          step.store === step.tool ? step.store : `${step.store} · ${step.tool}`
        }
        request={step.query || "-"}
        result={step.result || "-"}
        running={false}
        open={open}
        onOpenChange={setOpen}
      />
    </li>
  );
};

export const ExplorationTrace: FC<{
  trace: ExplorationTraceData;
  defaultOpen?: boolean;
  className?: string;
}> = ({ trace, defaultOpen = false, className }) => {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <CollapsibleRoot
      data-slot="exploration-trace"
      open={open}
      onOpenChange={setOpen}
      className={cn(
        "border-border/60 bg-muted/30 my-2 w-full rounded-xl border px-3 py-2",
        className,
      )}
    >
      <CollapsibleTrigger className="group/trigger flex w-full flex-col items-start gap-1.5 text-start outline-none">
        <span className="text-muted-foreground group-hover/trigger:text-foreground/90 flex items-center gap-1.5 text-[13.5px] transition-colors">
          <ChevronRightIcon className="size-3.5 shrink-0 opacity-60 transition-transform duration-200 group-data-open/trigger:rotate-90 group-data-panel-open/trigger:rotate-90 motion-reduce:transition-none" />
          <span className="text-foreground/90 font-medium">{trace.title}</span>
          <span className={cn(mono, "tabular-nums")}>
            · {trace.steps.length}단계
          </span>
        </span>
        <ExplorationPath path={trace.path} className="ps-5" />
      </CollapsibleTrigger>
      <CollapsibleContent className={cn(collapsePanel, "outline-none")}>
        <ol className="flex flex-col gap-1 pt-2">
          {trace.steps.map((step, i) => (
            <ExplorationStepItem key={i} step={step} index={i} />
          ))}
        </ol>
      </CollapsibleContent>
    </CollapsibleRoot>
  );
};
