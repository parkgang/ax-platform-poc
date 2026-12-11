from fastapi import FastAPI
from pydantic import BaseModel

from app.llm import generate_answer
from app.ontology import (
    get_job_learning_path,
    get_job_skills,
    get_skill_courses,
)

app = FastAPI(
    title="Ontology RAG API",
    description="Knowledge Graph based AI API",
    version="1.0.0",
)


class AskRequest(BaseModel):
    question: str
    job_name: str


@app.get("/")
def root():
    return {"message": "Ontology API is running"}


@app.get("/ontology/jobs/{job_name}/skills")
def job_skills(job_name: str):
    return get_job_skills(job_name)


@app.get("/ontology/skills/{skill_name}/courses")
def skill_courses(skill_name: str):
    return get_skill_courses(skill_name)


@app.get("/ontology/jobs/{job_name}/learning-path")
def learning_path(job_name: str):
    return get_job_learning_path(job_name)


@app.post("/ask")
def ask(request: AskRequest):

    ontology_data = get_job_learning_path(request.job_name)

    if not ontology_data:
        return {
            "answer": "해당 직무에 대한 온톨로지 데이터가 없습니다.",
            "ontology_data": [],
        }

    answer = generate_answer(request.question, ontology_data)

    return {
        "question": request.question,
        "ontology_data": ontology_data,
        "answer": answer,
    }
