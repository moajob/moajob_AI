"""F-07 희망 기업 맞춤 설계 테스트. LLM은 FakeClient로 대신합니다."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import lambda_function  # noqa: E402
from moajob_ai import company  # noqa: E402
from tests.test_ai import FakeClient  # noqa: E402

NOW = 1_800_000_000
DAY = 86400
JOBS = [
    {"id": "a1", "company": "당근", "title": "Backend Engineer", "description": "Kotlin, Spring, AWS, Kafka 경험",
     "postedAt": NOW - DAY, "expiresAt": 0},
    {"id": "a2", "company": "당근마켓", "title": "ML Engineer", "description": "Python, PyTorch, AWS",
     "postedAt": NOW - 30 * DAY, "expiresAt": 0},
    {"id": "a3", "company": "(주)당근", "title": "Data Engineer", "description": "Python, SQL, Spark, AWS",
     "postedAt": NOW - 2 * DAY, "expiresAt": NOW - DAY},
    {"id": "b1", "company": "쿠팡", "title": "Backend", "description": "Java, Spring", "postedAt": NOW, "expiresAt": 0},
]
PROFILE = {"skills": ["Python", "aws", "SQL"], "years": 0}


def test_overview_counts_company_skills_and_readiness():
    o = company.company_overview("당근", PROFILE, JOBS, now=NOW)
    assert o["postingCount"] == 3 and o["openPostings"] == 2 and o["newPostings"] == 2
    top = {s["name"]: s for s in o["topSkills"]}
    assert top["AWS"]["count"] == 3 and top["AWS"]["have"] is True
    assert top["Python"]["have"] and not top["Kotlin"]["have"]
    assert "Kotlin" in o["missingSkills"] and "AWS" not in o["missingSkills"]
    assert 0 < o["readiness"] < 100
    assert [j["id"] for j in o["sampleJobs"]] == ["a1", "a2"]  # 마감된 a3는 빠짐


def test_overview_unknown_company_is_empty():
    o = company.company_overview("없는회사", PROFILE, JOBS, now=NOW)
    assert o["postingCount"] == 0 and o["readiness"] == 0 and o["topSkills"] == []


def test_plan_uses_llm_and_only_company_jobs():
    plan = {"summary": "요약", "gaps": [{"skill": "Kafka", "why": "백엔드 공고에 반복", "priority": "high"}],
            "learningPlan": [{"title": "Kafka 기초", "detail": "튜토리얼", "weeks": 2}],
            "projectIdeas": ["이벤트 기반 알림 서버"], "resumeTips": ["AWS 경험을 앞으로"], "portfolioTips": ["README 보강"]}
    fake = FakeClient(plan)
    result = company.company_plan("당근", PROFILE, JOBS, resume_text="내 이력서", client=fake, now=NOW)
    assert result["plan"] == plan and result["postingCount"] == 3
    sent = fake.calls[0]["messages"][0]["content"]
    assert "Backend Engineer" in sent and "내 이력서" in sent and "Java, Spring" not in sent
    assert fake.calls[0]["output_config"]["effort"] == "medium"


def test_plan_for_unknown_company_is_value_error():
    with pytest.raises(ValueError):
        company.company_plan("없는회사", PROFILE, JOBS, client=FakeClient({}), now=NOW)


def test_lambda_companies_route(monkeypatch):
    monkeypatch.setattr(lambda_function, "load_jobs", lambda: JOBS)
    event = {"rawPath": "/ai/companies", "requestContext": {"http": {"method": "POST"}},
             "body": json.dumps({"companies": ["당근", "쿠팡"], "profile": PROFILE})}
    res = lambda_function.lambda_handler(event, None)
    body = json.loads(res["body"])
    assert res["statusCode"] == 200 and [c["company"] for c in body["companies"]] == ["당근", "쿠팡"]
    event["rawPath"] = "/ai/company"
    event["body"] = json.dumps({"company": "없는회사", "profile": PROFILE})
    assert lambda_function.lambda_handler(event, None)["statusCode"] == 400
