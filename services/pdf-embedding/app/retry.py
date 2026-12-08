"""외부 시스템(Ollama/Qdrant/Iceberg) 일시 장애용 짧은 재시도.

작업 단위 재시도(document_jobs.retry_count, 분 단위 backoff)와 별개로,
몇 초 안에 회복되는 순간 장애를 작업 실패로 만들지 않기 위한 것이다.
"""

import logging
import random
import time
from typing import Callable, TypeVar

T = TypeVar("T")
logger = logging.getLogger(__name__)


def retry(fn: Callable[[], T], what: str, attempts: int = 4, base_delay: float = 2.0, retry_on: tuple = (Exception,)) -> T:
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except retry_on as error:
            if attempt == attempts:
                raise
            delay = base_delay * 2 ** (attempt - 1) * (0.5 + random.random())
            logger.warning("%s 실패 (%d/%d), %.1f초 후 재시도: %s", what, attempt, attempts, delay, error)
            time.sleep(delay)
    raise AssertionError("unreachable")
