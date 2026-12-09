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


def test_job_detail_route(monkeypatch):
    jobs = {j["id"]: j for j in load_jobs()}
    job = next(iter(jobs.values()))
    stored = dict(job, id="gh#coupang#123")
    seen = []

    def fake_load_job(job_id):
        seen.append(job_id)
        return stored if job_id == stored["id"] else None

    monkeypatch.setattr(lambda_function, "load_job", fake_load_job)
    event = {"rawPath": "/jobs/gh%23coupang%23123", "requestContext": {"http": {"method": "GET"}}}
    res = lambda_function.lambda_handler(event, None)
    assert res["statusCode"] == 200 and seen == ["gh#coupang#123"]
    body = json.loads(res["body"])
    assert body["id"] == "gh#coupang#123" and body["title"] == job["title"]
    assert 0 <= body["fitScore"] <= 100 and "description" in body and "requirements" in body
    event["rawPath"] = "/jobs/none"
    assert lambda_function.lambda_handler(event, None)["statusCode"] == 404


def test_missing_api_key_is_friendly_error(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(llm, "_client", None)
    body = json.dumps({"portfolioText": "x"})
    res = lambda_function.lambda_handler({"rawPath": "/ai/portfolio", "body": body}, None)
    assert res["statusCode"] == 502 and "ANTHROPIC_API_KEY" in json.loads(res["body"])["error"]


def test_collector_keeps_korean_dev_jobs_only():
    from moajob_ai import collector
    raw = [
        {"id": 1, "title": "Backend Engineer (Java/Spring)", "location": {"name": "Seoul, South Korea"},
         "absolute_url": "https://example.com/1", "first_published": "2026-12-01T09:00:00+09:00",
         "content": "&lt;p&gt;5+ years of experience with Java, Spring Boot, MySQL&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Kafka 우대&lt;/li&gt;&lt;/ul&gt;"},
        {"id": 2, "title": "Backend Engineer", "location": {"name": "Seattle, WA"}, "content": ""},
        {"id": 3, "title": "Sales Manager", "location": {"name": "Seoul"}, "content": ""},
        {"id": 4, "title": "신입 데이터 분석가", "location": {"name": "서울"}, "content": "Python, SQL"},
    ]
    items, stats = collector.collect([{"token": "acme", "name": "에이크미"}], now=1_800_000_000,
                                     fetch=lambda token: raw)
    assert [i["id"] for i in items] == ["gh#acme#1", "gh#acme#4"]
    assert stats == {"acme": "2/4"}
    first = items[0]
    assert first["experience"] == "경력 5년 이상"
    assert first["skills"][:3] == ["Java", "Spring", "MySQL"]
    assert "<" not in first["description"] and "Kafka 우대" in first["description"]
    assert first["expiresAt"] == 0 and first["ttl"] > 1_800_000_000
    assert items[1]["experience"] == "신입"


def test_collector_survives_one_failing_company():
    from moajob_ai import collector

    def fetch(token):
        if token == "bad":
            raise OSError("timeout")
        return []
    items, stats = collector.collect([{"token": "bad", "name": "x"}, {"token": "ok", "name": "y"}], fetch=fetch)
    assert stats["bad"].startswith("error") and stats["ok"] == "0/0"


def test_jumpit_items():
    from moajob_ai import collector
    pages = {
        1: [{"id": 1, "title": "백엔드 개발자", "companyName": "점핏랩", "techStacks": ["Java", "Spring Boot", "MySQL"],
             "newcomer": True, "minCareer": 0, "maxCareer": 3, "locations": ["서울 강남구"],
             "alwaysOpen": False, "closedAt": "2026-12-31T23:59:59", "jobCategory": "서버/백엔드"},
            {"id": 2, "title": "마감된 공고", "companyName": "x", "techStacks": [], "alwaysOpen": False,
             "closedAt": "2020-01-01T23:59:59"}],
        2: [{"id": 3, "title": "iOS 개발자", "companyName": "y", "techStacks": ["Swift"], "newcomer": False,
             "minCareer": 5, "maxCareer": 20, "locations": [], "alwaysOpen": True}],
        3: [],
    }
    items, stat = collector.collect_jumpit(max_pages=10, now=1_796_000_000, fetch=lambda p: pages[p], pause=0)
    assert [i["id"] for i in items] == ["jumpit#1", "jumpit#3"] and stat == "2 from 3 pages"
    first = items[0]
    assert first["skills"] == ["Java", "Spring", "MySQL"] and first["experience"] == "신입/경력 ~3년"
    assert first["url"] == "https://jumpit.saramin.co.kr/position/1"
    assert first["expiresAt"] == collector.kst_end_of("2026-12-31T23:59:59")
    assert items[1]["expiresAt"] == 0 and items[1]["experience"] == "경력 5년 이상"


def test_collector_drops_ops_roles_but_keeps_engineers():
    from moajob_ai import collector
    seoul = {"name": "Seoul, South Korea"}
    titles = {
        "[쿠팡] 이츠 카탈로그 데이터 분석 및 운영개선 담당자 (SQL/자동화) - 주니어": False,
        "[쿠팡로지스틱스서비스] 밀크런 운송 관리 및 데이터 분석 담당자 모집": False,
        "[쿠팡] 이커머스 상품 데이터 및 운영 PMO (Senior / 영어 가능자)": False,
        "[쿠팡] Senior Program Manager (카탈로그 품질 및 데이터 분석)": False,
        "Principal, Risk (Security GRC)": False,
        "[CNTD Dept.] AI Investment & Strategy Analyst (7년 이상)": False,
        "[쿠팡풀필먼트서비스] 물류센터 물리보안 담당자 (인천 30센터)": False,
        "[AI Frontier Div.] AI Business Development (10년 이상)": False,
        "Senior Staff security engineer": True,
        "Staff Data Scientist - Fraud Strategy": True,
        "[Coupang] Principal, HR Technology Architect": True,
        "Software Engineer, Machine Learning - 검색 (품질)": True,
        "Data Analytics Engineer - 데이터 가치화": True,
        "[AI Research Div.] ML Infrastructure Engineer (5년 이하)": True,
        "신입 데이터 분석가": True,
        "Quarterly Planner": False,
    }
    for title, keep in titles.items():
        assert collector.is_target({"title": title, "location": seoul}) is keep, title


def test_collector_removes_stale_board_jobs():
    from moajob_ai import collector
    existing = ["gh#acme#1", "gh#acme#2", "gh#down#9", "jumpit#5"]
    stale = collector.stale_board_ids(existing, [{"id": "gh#acme#1"}], {"acme": "1/3", "down": "error: 500", "jumpit": "1"})
    assert stale == {"gh#acme#2"}  # 실패한 기업(down)과 점핏은 건드리지 않음


def test_score_does_not_reward_jobs_listing_few_skills():
    """요구 기술을 1개만 적은 공고가, 여러 개를 맞힌 공고보다 높게 나오면 안 됩니다 (배포 테스트에서 46점 vs 90점)."""
    profile = {"skills": ["Python", "AWS", "Docker"], "years": 0}
    base = {"title": "개발자", "experience": "신입", "location": "서울"}
    one = recommend.score_job(profile, dict(base, keywords="Python"))
    many = recommend.score_job(profile, dict(base, keywords="Python,AWS,Docker,Kubernetes,Linux,Go,Java"))
    assert many["score"] > one["score"]


def test_role_and_location_match_english_postings():
    profile = {"skills": ["Python"], "years": 0, "desired_roles": ["백엔드"], "locations": ["서울"]}
    base = {"experience": "경력무관", "keywords": "Python"}
    en = recommend.score_job(profile, dict(base, title="Staff Backend Engineer", location="Seoul, South Korea"))
    ko = recommend.score_job(profile, dict(base, title="백엔드 개발자", location="서울 강남구"))
    other = recommend.score_job(profile, dict(base, title="Security Engineer", location="SEOUL"))
    assert en["score"] == ko["score"]
    assert other["score"] == en["score"] - recommend.WEIGHTS["role"]
    assert recommend.location_match(["경기"], "판교")
    assert recommend.role_match(["AI"], "Machine Learning Engineer")
    assert not recommend.role_match(["AI"], "Maintenance Manager")


def test_jobs_without_skills_rank_below_matching_jobs():
    profile = {"skills": ["Python"], "years": 0}
    base = {"title": "담당자", "experience": "신입", "location": "서울"}
    none = recommend.score_job(profile, dict(base, title="HR 담당자"))
    match = recommend.score_job(profile, dict(base, keywords="Python,Django,AWS"))
    assert match["score"] > none["score"]
    # 내 기술이 비어 있으면 모든 공고가 같은 기술 점수
    empty = {"skills": [], "years": 0}
    assert recommend.score_job(empty, base)["score"] == recommend.score_job(empty, dict(base, keywords="Go"))["score"]
