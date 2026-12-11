import json
import os

import requests

OLLAMA_URL = os.getenv("OLLAMA_URL")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL")


def generate_answer(question, ontology_data):

    prompt = f"""
당신은 기업 직무 및 기술 교육 전문가입니다.

아래 제공된 온톨로지 데이터만을 근거로 답변하세요.

데이터에 존재하지 않는 사실은 만들어내지 마세요.

[온톨로지 데이터]

{json.dumps(ontology_data, ensure_ascii=False, indent=2)}

[사용자 질문]

{question}

[답변 규칙]

1. 온톨로지 데이터에 존재하는 정보를 우선 사용하세요.
2. 데이터에 없는 내용은 없다고 명시하세요.
3. 직무에 필요한 기술과 교육 과정을 구분하세요.
4. 이해하기 쉬운 한국어로 답변하세요.
"""

    response = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
        },
        timeout=180,
    )

    response.raise_for_status()

    return response.json()["message"]["content"]
