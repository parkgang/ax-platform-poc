class PermanentError(Exception):
    """다시 시도해도 결과가 같은 오류 (손상된 PDF, 텍스트 없음 등) → 재시도 없이 FAILED."""
