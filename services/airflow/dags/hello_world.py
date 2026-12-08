"""
Airflow 기본 동작 확인용 예제 DAG (Extract → Transform → Load)

- 실제 데이터 처리는 하지 않고, 태스크가 순서대로 실행되고
  앞 태스크의 반환값이 다음 태스크로 전달(XCom)되는지만 확인한다.
- TaskFlow API(@dag, @task) 방식: 함수의 반환값이 자동으로 XCom에 저장되고,
  다른 태스크 함수의 인자로 넘기면 의존 관계(순서)도 자동으로 잡힌다.
"""

import pendulum
from airflow.sdk import dag, task


@dag(
    dag_id="hello_world",
    # 5분마다 실행 (cron 표현식)
    schedule="*/5 * * * *",
    # 스케줄 계산 기준 시각. 시간대를 명시해야 한국 시간 기준으로 동작한다.
    start_date=pendulum.datetime(2026, 12, 8, tz="Asia/Seoul"),
    # start_date 이후 밀린 구간을 몰아서 실행하지 않는다
    catchup=False,
    # UI에서 DAG를 분류·검색할 때 쓰는 태그
    tags=["tutorial"],
)
def hello_world():

    @task
    def extract():
        """1단계: 데이터 수집. 반환값은 XCom으로 다음 태스크에 전달된다."""
        print("데이터 수집")

        return {
            "name": "Airflow",
            "version": "3.4.0",
        }

    @task
    def transform(data):
        """2단계: 데이터 정제. extract()의 반환값을 인자로 받는다."""
        print("데이터 정제")
        print(data)

        return data

    @task
    def load(data):
        """3단계: 데이터 저장. 마지막 태스크라 반환값이 없다."""
        print("데이터 저장")
        print(data)

    # 함수 호출 순서가 곧 태스크 실행 순서: extract → transform → load
    data = extract()
    transformed_data = transform(data)
    load(transformed_data)


# 모듈 최상단에서 DAG 함수를 호출해야 Airflow가 DAG로 등록한다
hello_world()
