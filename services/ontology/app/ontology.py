from app.database import execute_query


def get_job_skills(job_name):

    query = """
        MATCH
            (j:Job {name: $job_name})
            -[:REQUIRES]->
            (s:Skill)

        RETURN
            j.name AS job,
            collect(s.name) AS skills
    """

    return execute_query(query, {"job_name": job_name})


def get_skill_courses(skill_name):

    query = """
        MATCH
            (c:Course)-[:TEACHES]->
            (s:Skill {name: $skill_name})

        RETURN
            s.name AS skill,
            collect(c.name) AS courses
    """

    return execute_query(query, {"skill_name": skill_name})


def get_job_learning_path(job_name):

    query = """
        MATCH
            (j:Job {name: $job_name})
            -[:REQUIRES]->
            (s:Skill)
            <-[:TEACHES]-
            (c:Course)

        RETURN
            j.name AS job,
            s.name AS skill,
            collect(c.name) AS courses

        ORDER BY skill
    """

    return execute_query(query, {"job_name": job_name})
