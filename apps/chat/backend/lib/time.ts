// 기준일 · 학기 · 근속 기간 계산
import { config } from "../datasources/config";

export type Term = { year: number; semester: 1 | 2 };

/** 기준일 (YYYY-MM-DD). AS_OF_DATE 가 없으면 오늘 */
export function asOfDate(): string {
  if (config.asOfDate) return config.asOfDate;
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** 날짜가 속한 학기. 3~8월 = 1학기, 9~12월 = 2학기, 1~2월 = 전년도 2학기 */
export function termOf(date: string): Term {
  const [year, month] = date.split(/[-./]/).map(Number);
  if (month >= 3 && month <= 8) return { year, semester: 1 };
  if (month >= 9) return { year, semester: 2 };
  return { year: year - 1, semester: 2 };
}

/**
 * 납부일이 속한 학기. 등록금·기숙사비는 학기 시작 전에 내므로 학기 판단과 다르다.
 * 2~7월 = 1학기(2월 입사 납부), 8~12월 = 2학기(8월 입사 납부), 1월 = 전년도 2학기(환불 등)
 */
export function paymentTermOf(date: string): Term {
  const [year, month] = date.split(/[-./]/).map(Number);
  if (month >= 2 && month <= 7) return { year, semester: 1 };
  if (month >= 8) return { year, semester: 2 };
  return { year: year - 1, semester: 2 };
}

export const currentTerm = () => termOf(asOfDate());

export function nextTerm(t: Term): Term {
  return t.semester === 1
    ? { year: t.year, semester: 2 }
    : { year: t.year + 1, semester: 1 };
}

export function prevTerm(t: Term): Term {
  return t.semester === 2
    ? { year: t.year, semester: 1 }
    : { year: t.year - 1, semester: 2 };
}

export const termLabel = (t: Term) => `${t.year}-${t.semester}학기`;

export const sameTerm = (a: Term, b: Term) =>
  a.year === b.year && a.semester === b.semester;

/** 질문에서 학기 표현을 찾는다. 없으면 undefined */
export function parseTerm(question: string): Term | undefined {
  const now = currentTerm();
  if (/이번\s*학기|현재\s*학기|올\s*학기/.test(question)) return now;
  if (/다음\s*학기/.test(question)) return nextTerm(now);
  if (/지난\s*학기|저번\s*학기|직전\s*학기/.test(question))
    return prevTerm(now);

  const full = question.match(/(20\d{2})\s*(?:년|학년도|-)?\s*([12])\s*학기/);
  if (full)
    return { year: Number(full[1]), semester: Number(full[2]) as 1 | 2 };

  const short = question.match(/([12])\s*학기/);
  if (short) return { year: now.year, semester: Number(short[1]) as 1 | 2 };

  return undefined;
}

/**
 * 근속 기간. 퇴직자는 퇴직일까지, 재직자는 기준일까지 계산한다.
 * 마지막 날도 근무일로 보고 다음 날 기준으로 센다 (1995-03-01 ~ 2025-02-28 = 30년).
 */
export function tenure(hire: string, retire: string | null, asOf = asOfDate()) {
  const end = retire ?? asOf;
  const [hy, hm, hd] = hire.split("-").map(Number);
  const [ey, em, ed] = end.split("-").map(Number);
  const next = new Date(Date.UTC(ey, em - 1, ed + 1));

  let months =
    (next.getUTCFullYear() - hy) * 12 + (next.getUTCMonth() + 1 - hm);
  if (next.getUTCDate() < hd) months -= 1;

  const years = Math.floor(months / 12);
  const rest = months % 12;
  return {
    years,
    months: rest,
    text: rest ? `${years}년 ${rest}개월` : `${years}년`,
    until: retire ? `퇴직일 ${retire}까지` : `기준일 ${asOf}까지, 재직 중`,
  };
}
