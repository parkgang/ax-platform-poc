// PDF 본문에서 금액 · 학기 등 구조화된 값을 뽑는다 (영수증 3종, 장학금 증명서)
import {
  type DocChunk,
  type DocFilter,
  scrollDocs,
} from "../datasources/vector";
import { config } from "../datasources/config";
import { paymentTermOf, type Term } from "./time";

export type DocText = {
  docId: string;
  title: string;
  fileName: string;
  collection: string;
  text: string;
};

/**
 * 필터에 맞는 문서 본문을 문서 단위로 모은다.
 * 같은 문서가 두 컬렉션에 있으면 46개 문서가 모두 있고 표가 Markdown 인 documents 쪽을 쓴다.
 */
export async function loadDocTexts(filter: DocFilter): Promise<DocText[]> {
  const chunks = await scrollDocs(filter);
  const byDoc = new Map<string, DocChunk[]>();
  for (const chunk of chunks) {
    if (!chunk.docId) continue;
    const list = byDoc.get(chunk.docId) ?? [];
    list.push(chunk);
    byDoc.set(chunk.docId, list);
  }

  return [...byDoc.entries()]
    .map(([docId, list]) => {
      const preferred = list.some(
        (c) => c.collection === config.qdrantCollection,
      )
        ? config.qdrantCollection
        : list[0].collection;
      const own = list
        .filter((c) => c.collection === preferred)
        .sort((a, b) => a.chunkIndex - b.chunkIndex);
      return {
        docId,
        title: own[0].title ?? own[0].fileName,
        fileName: own[0].fileName,
        collection: preferred,
        text: own.map((c) => c.content).join("\n"),
      };
    })
    .sort((a, b) => a.docId.localeCompare(b.docId));
}

const won = (value: string) => Number(value.replaceAll(",", ""));

// ---------------------------------------------------------------------------
// 기숙사 영수증: 수납영수증(표) · 신용카드 매출전표 · 식비 환불확인서
// ---------------------------------------------------------------------------

export type Receipt = {
  docId: string;
  kind: "수납영수증" | "카드전표" | "환불확인서";
  receiptNo: string;
  paidAt: string;
  item: string;
  amount: number;
  term: Term;
  termSource: "문서 표기" | "거래일로 추정";
  unauthorizedNights?: number;
};

export function parseReceipt(doc: DocText): Receipt | null {
  const t = doc.text;

  if (t.includes("환불 확인서") || t.includes("환불금액")) {
    const amount = t.match(/환불금액\s*[:：]?\s*([\d,]+)\s*원/);
    const date = t.match(
      /환불일자\s*[:：]?\s*(\d{4})[.\-/](\d{2})[.\-/](\d{2})/,
    );
    if (!amount || !date) return null;
    const paidAt = `${date[1]}-${date[2]}-${date[3]}`;
    return {
      docId: doc.docId,
      kind: "환불확인서",
      receiptNo: t.match(/문서번호\s*[:：]?\s*(\S+)/)?.[1] ?? "-",
      paidAt,
      item: /식비|식권/.test(t) ? "식비 환불" : "환불",
      amount: -won(amount[1]), // 환불은 음수
      term: paymentTermOf(paidAt),
      termSource: "거래일로 추정",
    };
  }

  if (t.includes("매출전표") || t.includes("승인금액")) {
    const amount = t.match(/승인금액\s*[:：]?\s*([\d,]+)\s*원/);
    const date = t.match(
      /거래일시\s*[:：]?\s*(\d{4})[.\-/](\d{2})[.\-/](\d{2})/,
    );
    if (!amount || !date) return null;
    const paidAt = `${date[1]}-${date[2]}-${date[3]}`;
    return {
      docId: doc.docId,
      kind: "카드전표",
      receiptNo: t.match(/승인번호\s*[:：]?\s*(\S+)/)?.[1] ?? "-",
      paidAt,
      item: t.match(/상품명\s*[:：]?\s*([^\n-]+?)\s*-/)?.[1].trim() ?? "식비",
      amount: won(amount[1]),
      term: paymentTermOf(paidAt),
      termSource: "거래일로 추정",
    };
  }

  // 수납영수증: | 항목 | 내역 | 금액 | 표의 데이터 행
  const total = t.match(/합계\s*금액\s*[:：]?\s*([\d,]+)\s*원/);
  const date = t.match(/(\d{4}-\d{2}-\d{2})/);
  if (!total || !date) return null;
  const row = t.match(
    /^\|\s*([^|\n]+?)\s*\|\s*([^|\n]*?)\s*\|\s*([\d,]+)원\s*\|/m,
  );
  const termText = t.match(/(\d{4})학년도\s*([12])학기/);
  const term = termText
    ? { year: Number(termText[1]), semester: Number(termText[2]) as 1 | 2 }
    : paymentTermOf(date[1]);
  const nights = row?.[2].match(/무단외박\s*(\d+)\s*회/);
  return {
    docId: doc.docId,
    kind: "수납영수증",
    receiptNo: t.match(/R\d{2}-\d{4}-\d{4}/)?.[0] ?? "-",
    paidAt: date[1],
    item: row?.[1] ?? "기숙사 수납",
    amount: won(total[1]),
    term,
    termSource: termText ? "문서 표기" : "거래일로 추정",
    unauthorizedNights: nights ? Number(nights[1]) : undefined,
  };
}

// ---------------------------------------------------------------------------
// 장학금 수혜 증명서
// ---------------------------------------------------------------------------

export type ScholarshipCert = {
  docId: string;
  name: string;
  term: Term;
  amount: number;
};

export function parseScholarshipCert(doc: DocText): ScholarshipCert | null {
  const t = doc.text;
  const name = t.match(/장학명\s*\|?\s*([^|\n]+?)\s*(\||\n)/);
  const term = t.match(/(\d{4})학년도\s*([12])학기/);
  const amount = t.match(/장학금액\s*\|?\s*([\d,]+)\s*원/);
  if (!name || !term || !amount) return null;
  return {
    docId: doc.docId,
    name: name[1].trim(),
    term: { year: Number(term[1]), semester: Number(term[2]) as 1 | 2 },
    amount: won(amount[1]),
  };
}
