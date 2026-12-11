import pendulum
from airflow.sdk import dag, task


@dag(
    dag_id="hello_world",
    schedule="*/5 * * * *",
    start_date=pendulum.datetime(2026, 12, 8, tz="Asia/Seoul"),
    catchup=False,
    tags=["tutorial"],
)
def hello_world():

    @task
    def extract():
        print("데이터 수집")

        return {
            "name": "Airflow",
            "version": "3.4.0",
        }

    @task
    def transform(data):
        print("데이터 정제")
        print(data)

        return data

    @task
    def load(data):
        print("데이터 저장")
        print(data)

    data = extract()
    transformed_data = transform(data)
    load(transformed_data)


hello_world()
