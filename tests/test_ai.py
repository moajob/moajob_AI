"""API 키 없이 도는 테스트. LLM 호출은 FakeClient가 정해진 JSON을 돌려줍니다."""
import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import lambda_function  # noqa: E402
from moajob_ai import analyze, llm, recommend, resume, skills  # noqa: E402

SAMPLES = os.path.join(os.path.dirname(__file__), "..", "samples")


class FakeClient:
    def __init__(self, payload, stop_reason="end_turn"):
        self.payload, self.stop_reason, self.calls = payload, stop_reason, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            stop_reason=self.stop_reason,
            content=[SimpleNamespace(type="text", text=json.dumps(self.payload, ensure_ascii=False))],
        )


def load_jobs():
    with open(os.path.join(SAMPLES, "sample_jobs.json"), encoding="utf-8") as f:
        return json.load(f)


def test_extract_skills_normalizes_aliases():
    assert skills.extract_skills("Spring Boot, 파이썬, k8s 경험자") == ["Spring", "Python", "Kubernetes"]
    # 'go'가 다른 단어 속에서 잡히지 않아야 합니다
    assert "Go" not in skills.extract_skills("google cargo")


def test_job_skills_drops_korean_job_tags():
    job = {"title": "백엔드 개발자", "keywords": "백엔드/서버개발,Java,스프링"}
    assert skills.job_skills(job) == ["Java", "Spring"]


def test_experience_fit():
    assert recommend.experience_fit("신입", 0) == 1.0
    assert recommend.experience_fit("경력무관", 5) == 1.0
    assert recommend.experience_fit("경력 1~3년", 2) == 1.0
    assert recommend.experience_fit("경력 3~5년", 0) == 0.0


def test_recommend_ranks_matching_jobs_first_and_skips_expired():
    jobs = load_jobs()
    now = min(j["postedAt"] for j in jobs)
    profile = {"skills": ["Python", "PyTorch"], "years": 0, "desired_roles": ["AI"], "locations": ["서울"]}
    result = recommend.recommend(profile, jobs, limit=5, now=now)
    assert result[0]["score"] >= result[-1]["score"]
    assert "Python" in result[0]["matchedSkills"]

    expired = dict(jobs[0], id="old", expiresAt=now - 1)
    ids = [j["id"] for j in recommend.recommend(profile, [expired], now=now)]
    assert ids == []


def test_tailor_resume_flags_unverified_skills():
    fake = FakeClient({
        "tailored_resume": "## 기술\nPython, PyTorch, Kubernetes",
        "changes": [],
        "emphasized_skills": ["Python"],
        "missing_requirements": ["MLOps 경험"],
    })
    out = resume.tailor_resume(
        {"title": "AI 엔지니어", "keywords": "Python,PyTorch,MLOps"},
        {"skills": ["Python"]},
        "PyTorch로 이미지 분류 프로젝트",
        client=fake,
    )
    assert out["unverifiedSkills"] == ["Kubernetes"]
    assert out["missingRequirements"] == ["MLOps 경험"]
    call = fake.calls[0]
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["fallbacks"] == "default"


def test_refusal_becomes_llm_error():
    fake = FakeClient({}, stop_reason="refusal")
    try:
        llm.ask_json("s", "u", {"type": "object"}, client=fake)
    except llm.LLMError:
        return
    raise AssertionError("LLMError가 나야 합니다")


def test_enrich_job_fills_fields_from_crawled_text():
    fake = FakeClient({
        "company": "모아테크", "title": "백엔드 개발자", "skills": ["spring boot", "MySQL"],
        "requirements": ["Java 실무 1년 이상"], "preferred": ["AWS 경험"],
        "location": "서울 강남구", "experience": "경력 1년 이상", "jobType": "정규직",
        "deadline": "2026-12-31",
    })
    raw = {"id": "wanted#1", "source": "wanted", "url": "https://example.com/1",
           "title": "백엔드 개발자", "company": "", "description": "Java, Spring Boot, Redis 사용"}
    item = analyze.enrich_job(raw, client=fake, now=1_790_000_000)
    assert item["company"] == "모아테크"
    assert item["skills"][:2] == ["Spring", "MySQL"]
    assert "Redis" in item["skills"]
    assert item["expiresAt"] == analyze.deadline_to_timestamp("2026-12-31") > 0
    assert "Spring" in skills.job_skills(item)


def test_lambda_routes():
    event = {"rawPath": "/ai/recommend",
             "body": json.dumps({"profile": {"skills": ["Java"]}, "jobs": load_jobs(), "limit": 3})}
    res = lambda_function.lambda_handler(event, None)
    assert res["statusCode"] == 200
    assert json.loads(res["body"])["count"] <= 3
    assert lambda_function.lambda_handler({"rawPath": "/ai/nope", "body": "{}"}, None)["statusCode"] == 404
    bad = {"rawPath": "/ai/resume", "body": "{}"}
    assert lambda_function.lambda_handler(bad, None)["statusCode"] == 400


def test_frontend_dto_matches_fe_contract():
    from moajob_ai import frontend_api
    jobs = load_jobs()
    now = max(j["postedAt"] for j in jobs)
    rec = frontend_api.recommendations_response(jobs, now=now)
    job = rec["jobs"][0]
    # moajob_FE src/api/dto.ts JobDto 필드
    for key in ["id", "company", "title", "fitScore", "matchedSkills", "missingSkills",
                "location", "career", "deadline", "source", "sourceUrl", "saved"]:
        assert key in job
    scores = [j["fitScore"] for j in rec["jobs"]]
    assert scores == sorted(scores, reverse=True)
    assert len(job["deadline"]) == 10 and job["sourceUrl"] is None  # 샘플 url '#'은 링크로 내보내지 않음

    dash = frontend_api.dashboard_response(jobs, now=now)
    assert dash["userName"] and len(dash["todayJobs"]) <= 4
    deadlines = [j["deadline"] for j in dash["closingJobs"]]
    assert deadlines == sorted(deadlines)


def test_lambda_get_routes(monkeypatch):
    monkeypatch.setattr(lambda_function, "load_jobs", load_jobs)
    for path in ["/dashboard", "/recommendations"]:
        event = {"rawPath": path, "requestContext": {"http": {"method": "GET"}}}
        assert lambda_function.lambda_handler(event, None)["statusCode"] == 200
    event = {"rawPath": "/ai/resume", "requestContext": {"http": {"method": "GET"}}}
    assert lambda_function.lambda_handler(event, None)["statusCode"] == 404


def test_missing_api_key_is_friendly_error(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(llm, "_client", None)
    body = json.dumps({"portfolioText": "x"})
    res = lambda_function.lambda_handler({"rawPath": "/ai/portfolio", "body": body}, None)
    assert res["statusCode"] == 502 and "ANTHROPIC_API_KEY" in json.loads(res["body"])["error"]
