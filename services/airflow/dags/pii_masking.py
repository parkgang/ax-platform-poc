"""개인정보(PII) 마스킹 유틸리티.

Iceberg → consumer 동기화 태스크에서 행(dict)을 적재하기 전에 호출한다.

- 마스킹 대상은 "테이블"이 아니라 "컬럼 이름"으로 정한다 (PII_COLUMN_RULES).
  어떤 테이블이든 resident_no / phone 컬럼이 있으면 마스킹된다.
- 이름(name)은 마스킹하지 않는다. 챗봇이 이름으로 사람을 찾아야 하기 때문이다.
- 순수 함수라 외부 의존성이 없고, 입력 dict 는 바꾸지 않고 새 dict 를 돌려준다.
- 이미 마스킹된 값('*' 포함)은 그대로 두므로 같은 행을 여러 번 처리해도 결과가 같다.

사용 예:
    from pii_masking import mask_rows
    rows = mask_rows("students", rows)
"""

from __future__ import annotations

import re
from typing import Any, Callable, Iterable, Mapping

MASK_CHAR = "*"


def mask_resident_no(value: str) -> str:
    """주민등록번호: 생년월일 + 성별 자리만 남긴다. 040312-3123456 → 040312-3******"""
    digits = re.sub(r"\D", "", value)
    if len(digits) == 13:
        return f"{digits[:6]}-{digits[6]}{MASK_CHAR * 6}"
    # 형식이 다르면 숫자를 전부 가린다 (원본이 새지 않는 쪽을 택한다)
    return re.sub(r"\d", MASK_CHAR, value)


def mask_phone(value: str) -> str:
    """휴대폰 번호: 가운데 자리를 가린다. 010-1234-5678 → 010-****-5678"""
    digits = re.sub(r"\D", "", value)
    if len(digits) in (10, 11):
        middle = len(digits) - 7
        return f"{digits[:3]}-{MASK_CHAR * middle}-{digits[-4:]}"
    # 형식이 다르면 끝 4자리만 남긴다
    keep_from = len(digits) - 4
    out, seen = [], 0
    for ch in value:
        if ch.isdigit():
            out.append(ch if seen >= keep_from else MASK_CHAR)
            seen += 1
        else:
            out.append(ch)
    return "".join(out)


# 컬럼 이름(소문자) → 마스킹 함수. 대상 컬럼을 늘리려면 여기에만 추가한다.
PII_COLUMN_RULES: dict[str, Callable[[str], str]] = {
    "resident_no": mask_resident_no,
    "phone": mask_phone,
}

# 특정 테이블에서 이름이 다른 컬럼을 추가로 가려야 할 때만 쓴다. 예: {"staff": {"mobile": mask_phone}}
TABLE_EXTRA_RULES: dict[str, dict[str, Callable[[str], str]]] = {}


def _rules_for(table: str | None) -> dict[str, Callable[[str], str]]:
    rules = dict(PII_COLUMN_RULES)
    if table:
        rules.update(TABLE_EXTRA_RULES.get(table.split(".")[-1].lower(), {}))
    return rules


def _mask_value(rule: Callable[[str], str], value: Any) -> Any:
    if value is None or value == "":
        return value
    text = str(value)
    if MASK_CHAR in text:  # 이미 마스킹됨
        return text
    return rule(text)


def mask_row(table: str | None, row: Mapping[str, Any]) -> dict[str, Any]:
    """한 행을 마스킹한 새 dict 를 돌려준다. 대상 컬럼이 없으면 그대로 복사한다."""
    rules = _rules_for(table)
    masked = dict(row)
    for col, value in row.items():
        rule = rules.get(str(col).lower())
        if rule is not None:
            masked[col] = _mask_value(rule, value)
    return masked


def mask_rows(table: str | None, rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """여러 행을 마스킹한다. 결과는 list 라 XCom 으로 그대로 넘길 수 있다."""
    return [mask_row(table, r) for r in rows]


def masked_columns(table: str | None, columns: Iterable[str]) -> list[str]:
    """주어진 컬럼 중 마스킹 대상인 것 (로그 출력용)."""
    rules = _rules_for(table)
    return [c for c in columns if str(c).lower() in rules]
