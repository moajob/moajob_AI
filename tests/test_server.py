"""FastAPI 서버 테스트. DynamoDB와 LLM 없이 돕니다."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from moajob_ai import server, store  # noqa: E402
from moajob_ai.llm import LLMError  # noqa: E402

SAMPLES = os.path.join(os.path.dirname(__file__), "..", "samples")


def sample_jobs():
    with open(os.path.join(SAMPLES, "sample_jobs.json"), encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def client(monkeypatch):
    jobs = sample_jobs()
    monkeypatch.setattr(store, "load_jobs", lambda: jobs)
    monkeypatch.setattr(store, "load_job", lambda i: next((j for j in jobs if j["id"] == i), None))
    return TestClient(server.app)


def test_health(client):
    res = client.get("/health")
    assert res.status_code == 200 and res.json()["status"] == "ok"


def test_frontend_routes(client):
    rec = client.get("/recommendations").json()
    assert {"baseDate", "jobs"} <= rec.keys()
    assert {"userName", "todayJobs", "closingJobs"} <= client.get("/dashboard").json().keys()


def test_job_detail_with_hash_in_id(client, monkeypatch):
    job = dict(sample_jobs()[0], id="jumpit#123")
    monkeypatch.setattr(store, "load_job", lambda i: job if i == "jumpit#123" else None)
    res = client.get("/jobs/jumpit%23123")
    assert res.status_code == 200
    assert res.json()["id"] == "jumpit#123"
    assert client.get("/jobs/none").json() == {"error": "없는 경로이거나 찾을 수 없는 공고입니다."}


def test_recommend_uses_given_profile(client):
    body = {"profile": {"skills": ["Python"], "years": 0}, "limit": 3}
    res = client.post("/ai/recommend", json=body).json()
    assert res["count"] == len(res["jobs"]) <= 3


def test_bad_request_is_400_with_error_message(client):
    res = client.post("/ai/resume", json={"job": {}})
    assert res.status_code == 400
    assert "error" in res.json()


def test_llm_error_is_502(client, monkeypatch):
    def boom(*args, **kwargs):
        raise LLMError("AI 기능이 아직 켜지지 않았습니다.")

    monkeypatch.setattr(server, "review_portfolio", boom)
    res = client.post("/ai/portfolio", json={"portfolioText": "내 프로젝트"})
    assert res.status_code == 502
    assert res.json() == {"error": "AI 기능이 아직 켜지지 않았습니다."}


def test_resume_passes_profile_dict(client, monkeypatch):
    seen = {}

    def fake(job, profile, text):
        seen.update(job=job, profile=profile, text=text)
        return {"tailoredResume": text}

    monkeypatch.setattr(server, "tailor_resume", fake)
    body = {"job": {"title": "백엔드"}, "profile": {"name": "한울", "skills": ["Python"]}, "resumeText": "이력서"}
    assert client.post("/ai/resume", json=body).json() == {"tailoredResume": "이력서"}
    assert seen["profile"]["name"] == "한울" and seen["profile"]["skills"] == ["Python"]


def test_company_routes(client, monkeypatch):
    from moajob_ai import company as company_mod

    r = client.post("/ai/companies", json={"companies": ["없는회사"], "profile": {"skills": ["Python"]}})
    assert r.status_code == 200 and r.json()["companies"][0]["postingCount"] == 0
    assert client.post("/ai/companies", json={"companies": [], "profile": {}}).status_code == 400

    monkeypatch.setattr(server, "company_plan", lambda c, p, jobs, r, pf: {"company": c, "plan": {}, "resume": r})
    r = client.post("/ai/company", json={"company": "당근", "profile": {"skills": []}, "resumeText": "이력서"})
    assert r.status_code == 200 and r.json() == {"company": "당근", "plan": {}, "resume": "이력서"}


def test_extract_text_upload(client):
    res = client.post("/ai/extract-text", files={"file": ("이력서.txt", "Python 백엔드".encode(), "text/plain")})
    assert res.status_code == 200 and res.json()["text"] == "Python 백엔드"
    res = client.post("/ai/extract-text", files={"file": ("a.png", b"\x89PNG", "image/png")})
    assert res.status_code == 400 and "지원하지 않는" in res.json()["error"]


def test_portfolio_needs_text_or_url(client):
    res = client.post("/ai/portfolio", json={})
    assert res.status_code == 400
