"""백엔드(moajob_BE AiServerHttpAdapter)가 보내는 요청 모양과 읽는 응답 필드를 그대로 확인합니다.

BE 쪽 기준 파일: src/main/java/com/moajob/ai/application/port/out/*.java, JobDetailService.toPosting
여기가 깨지면 BE 응답이 비거나 502가 납니다. 필드를 바꾸기 전에 BE 담당과 맞추세요.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient

from moajob_ai import company, portfolio, resume, server, store

SAMPLES = os.path.join(os.path.dirname(__file__), "..", "samples")

# BE AiProfile: name, skills, years, desired_roles, locations, wish_companies
BE_PROFILE = {"name": "환희", "skills": ["Java", "Python"], "years": 0,
              "desired_roles": ["백엔드"], "locations": ["서울"], "wish_companies": ["다솜"]}

# BE record 필드 -> 기대 타입
RECOMMEND_JOB = {"id": str, "title": str, "company": str, "location": str, "experience": str, "url": str,
                 "source": str, "expiresAt": int, "score": int, "matchedSkills": list, "missingSkills": list,
                 "wishCompany": bool, "postedAt": int}
JOB_DETAIL = ["title", "company", "location", "career", "deadline", "source", "sourceUrl", "jobType", "education",
              "salary", "skills", "description", "requirements", "preferred", "postedAt", "collectedAt"]


@pytest.fixture
def client(monkeypatch):
    with open(os.path.join(SAMPLES, "sample_jobs.json"), encoding="utf-8") as f:
        jobs = json.load(f)
    monkeypatch.setattr(store, "load_jobs", lambda: jobs)
    monkeypatch.setattr(store, "load_job", lambda i: next((j for j in jobs if j["id"] == i), None))
    return TestClient(server.app), jobs


def test_recommend_fields_match_be_record(client):
    c, _ = client
    res = c.post("/ai/recommend", json={"profile": BE_PROFILE, "limit": 200})
    assert res.status_code == 200
    body = res.json()
    assert isinstance(body["count"], int) and body["jobs"]
    for job in body["jobs"]:
        for key, typ in RECOMMEND_JOB.items():
            assert isinstance(job.get(key), typ), (key, job.get(key))


def test_profile_nulls_are_accepted(client):
    c, _ = client
    nulls = dict.fromkeys(BE_PROFILE)
    assert c.post("/ai/recommend", json={"profile": nulls, "limit": 1}).status_code == 200


def test_job_detail_fields_and_hash_id(client):
    c, jobs = client
    job_id = jobs[0]["id"]
    res = c.get("/jobs/" + job_id.replace("#", "%23"))
    assert res.status_code == 200
    body = res.json()
    for key in JOB_DETAIL:
        assert key in body, key
    assert c.get("/jobs/none%23x").status_code == 404  # BE는 404만 '없는 공고'로 봅니다


def test_detail_response_works_as_resume_job(client, monkeypatch):
    """BE는 GET /jobs/{id} 응답을 그대로 /ai/resume 의 job 으로 넘깁니다."""
    c, jobs = client
    detail = c.get("/jobs/" + jobs[0]["id"].replace("#", "%23")).json()
    summary = resume._job_summary(detail)
    assert detail["title"] in summary and "경력 조건" in summary

    seen = {}

    def fake(system, user, schema, **kw):
        seen["user"] = user
        return {"tailored_resume": "# 이력서", "changes": [{"section": "s", "before": "b", "after": "a", "reason": "r"}],
                "emphasized_skills": [], "missing_requirements": []}

    monkeypatch.setattr(resume.llm, "ask_json", fake)
    res = c.post("/ai/resume", json={"job": detail, "profile": BE_PROFILE, "resumeText": "이력서"})
    assert res.status_code == 200
    assert set(res.json()) >= {"tailoredResume", "changes", "emphasizedSkills", "missingRequirements",
                               "unverifiedSkills"}
    assert set(res.json()["changes"][0]) == {"section", "before", "after", "reason"}


def test_portfolio_body_from_be(client, monkeypatch):
    c, _ = client

    def fake(system, user, schema, **kw):
        return {"scores": {k: {"score": 3, "evidence": "e"} for k in portfolio.CRITERIA},
                "strengths": [], "improvements": [], "suggestions": []}

    monkeypatch.setattr(portfolio.llm, "ask_json", fake)
    # BE는 없는 값을 빈 문자열로 보냅니다
    res = c.post("/ai/portfolio", json={"portfolioText": "내 프로젝트", "portfolioUrl": ""})
    assert res.status_code == 200
    assert set(res.json()["scores"]) == {"project_description", "tech_rationale", "problem_solving", "documentation"}
    # 둘 다 비면 400 + {"error"} (BE가 사용자 문구로 그대로 보여 줌)
    res = c.post("/ai/portfolio", json={"portfolioText": "", "portfolioUrl": ""})
    assert res.status_code == 400 and res.json()["error"]


def test_company_routes_from_be(client, monkeypatch):
    c, _ = client
    res = c.post("/ai/companies", json={"companies": ["다솜", "없는회사"], "profile": BE_PROFILE})
    assert res.status_code == 200
    first = res.json()["companies"][0]
    assert set(first) >= {"company", "postingCount", "openPostings", "newPostings", "readiness", "topSkills",
                          "missingSkills", "sampleJobs"}

    res = c.post("/ai/company", json={"company": "없는회사", "profile": BE_PROFILE,
                                      "resumeText": "", "portfolioText": ""})
    assert res.status_code == 400 and res.json()["error"]  # BE: 400 -> INVALID_REQUEST로 문구 전달

    monkeypatch.setattr(company.llm, "ask_json", lambda *a, **k: {
        "summary": "s", "gaps": [], "learningPlan": [], "projectIdeas": [], "resumeTips": [], "portfolioTips": []})
    name = first["company"] if first["postingCount"] else None
    if name:
        res = c.post("/ai/company", json={"company": name, "profile": BE_PROFILE, "resumeText": "", "portfolioText": ""})
        assert res.status_code == 200 and {"readiness", "topSkills", "missingSkills", "plan"} <= set(res.json())


def test_extract_text_multipart_from_be(client):
    c, _ = client
    res = c.post("/ai/extract-text", files={"file": ("이력서.md", "# 김모아".encode())})
    assert res.status_code == 200
    assert set(res.json()) >= {"filename", "type", "text", "chars", "truncated"}
