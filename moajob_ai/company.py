"""F-07 희망 기업 맞춤 설계.

입력: 희망 기업 이름, 내 정보(profile), (선택) 이력서·포트폴리오 텍스트
처리: 그 기업의 과거·현재 공고에서 자주 요구하는 기술을 모아 내 정보와 비교
출력: 준비도(0~100), 자주 요구하는 기술(내가 가졌는지 표시), 부족한 기술
      + (LLM) 부족 역량, 추천 학습·프로젝트 방향, 이력서·포트폴리오 보완점

company_overview  : LLM 없이 숫자만 계산 (빠름). 대시보드의 희망 기업 카드용
company_plan      : overview + LLM 준비 계획 (수십 초)
"""
import json
import re
import time
from collections import Counter

from . import llm
from .skills import job_skills, normalize_skill

DAY = 24 * 60 * 60
TOP_N = 10  # 준비도 계산과 화면에 쓰는 상위 기술 개수


def _norm(name):
    """'(주)당근마켓', '당근 ' -> '당근마켓', '당근' 처럼 비교용으로 다듬기."""
    name = re.sub(r"\(주\)|㈜|주식회사|\s+", "", name or "")
    return name.lower()


def jobs_of(company, jobs):
    """회사 이름이 서로를 포함하면 같은 회사로 봅니다 (예: '쿠팡' ↔ '쿠팡로지스틱스서비스'는 포함)."""
    target = _norm(company)
    if not target:
        return []
    return [j for j in jobs if target in _norm(j.get("company")) or _norm(j.get("company")) == target]


def company_overview(company, profile, jobs, now=None):
    now = int(now if now is not None else time.time())
    mine = {normalize_skill(s).lower() for s in profile.get("skills", [])}
    picked = jobs_of(company, jobs)

    counts = Counter()
    for job in picked:
        for skill in set(job_skills(job)):
            counts[skill] += 1

    top = counts.most_common(TOP_N)
    top_skills = [
        {"name": name, "count": n, "ratio": round(n / len(picked), 2), "have": name.lower() in mine}
        for name, n in top
    ]
    # 준비도: 자주 요구하는 기술을 요구 빈도로 가중해서 얼마나 갖췄는지
    total = sum(n for _, n in top)
    readiness = round(100 * sum(s["count"] for s in top_skills if s["have"]) / total) if total else 0

    open_jobs = [j for j in picked if not j.get("expiresAt") or j["expiresAt"] >= now]
    return {
        "company": company,
        "postingCount": len(picked),
        "openPostings": len(open_jobs),
        "newPostings": sum(1 for j in picked if (j.get("postedAt") or 0) >= now - 7 * DAY),
        "readiness": readiness,
        "topSkills": top_skills,
        "missingSkills": [s["name"] for s in top_skills if not s["have"]],
        "sampleJobs": [
            {"id": j.get("id"), "title": j.get("title", ""), "url": j.get("url", "")}
            for j in sorted(open_jobs, key=lambda j: -(j.get("postedAt") or 0))[:5]
        ],
    }


SYSTEM = """당신은 개발자 취업 준비생의 커리어 코치입니다. 지원자가 가고 싶은 회사 하나에 맞춰 준비 계획을 세웁니다.

규칙:
- 회사가 실제로 낸 공고 요약과 통계만 근거로 씁니다. 공고에 없는 회사 정보(연봉, 문화, 면접 과정 등)를 지어내지 않습니다.
- 지원자의 정보·이력서·포트폴리오에 없는 경험을 있다고 가정하지 않습니다.
- 부족 역량은 공고에서 반복되는 요구부터, 중요도 순으로 씁니다.
- 학습·프로젝트 방향은 취업 준비생이 몇 주 안에 실제로 할 수 있는 크기로, 구체적으로 씁니다.
- 이력서·포트폴리오가 주어지지 않으면 해당 보완점은 "무엇을 넣으면 좋은지" 위주로 씁니다.
- 모든 답은 한국어로 씁니다."""

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "gaps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "skill": {"type": "string"},
                    "why": {"type": "string"},
                    "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                },
                "required": ["skill", "why", "priority"],
                "additionalProperties": False,
            },
        },
        "learningPlan": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "detail": {"type": "string"},
                    "weeks": {"type": "integer"},
                },
                "required": ["title", "detail", "weeks"],
                "additionalProperties": False,
            },
        },
        "projectIdeas": {"type": "array", "items": {"type": "string"}},
        "resumeTips": {"type": "array", "items": {"type": "string"}},
        "portfolioTips": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "gaps", "learningPlan", "projectIdeas", "resumeTips", "portfolioTips"],
    "additionalProperties": False,
}


def _job_digest(job, limit=700):
    parts = [f"- {job.get('title', '')} ({job.get('experience', '')})"]
    for key in ("requirements", "preferred"):
        if job.get(key):
            parts.append(f"  {key}: " + "; ".join(job[key])[:limit])
    if not job.get("requirements") and job.get("description"):
        parts.append("  본문: " + job["description"][:limit].replace("\n", " "))
    return "\n".join(parts)


def company_plan(company, profile, jobs, resume_text="", portfolio_text="", client=None, now=None):
    overview = company_overview(company, profile, jobs, now=now)
    if not overview["postingCount"]:
        raise ValueError(f"'{company}' 회사의 공고가 아직 없습니다. 회사 이름을 확인해 주세요.")

    picked = jobs_of(company, jobs)
    digests = "\n".join(_job_digest(j) for j in picked[:12])
    stats = {k: overview[k] for k in ("postingCount", "readiness", "topSkills", "missingSkills")}
    user = (
        f"<company>{company}</company>\n\n"
        "<stats>\n" + json.dumps(stats, ensure_ascii=False) + "\n</stats>\n\n"
        "<job_postings>\n" + digests + "\n</job_postings>\n\n"
        "<profile>\n" + json.dumps(profile, ensure_ascii=False) + "\n</profile>\n\n"
    )
    if resume_text:
        user += "<resume>\n" + resume_text[:6000] + "\n</resume>\n\n"
    if portfolio_text:
        user += "<portfolio>\n" + portfolio_text[:6000] + "\n</portfolio>\n\n"
    user += "이 회사에 지원하기 위한 준비 계획을 세워 주세요."

    # 30초 안팎에 끝나도록 medium으로 둡니다 (Lambda 앞 API Gateway 제한).
    plan = llm.ask_json(SYSTEM, user, SCHEMA, effort="medium", max_tokens=8000, client=client)
    return {**overview, "plan": plan}
