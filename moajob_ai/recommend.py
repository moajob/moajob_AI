"""F-03 맞춤 공고 추천: 내 정보와 공고를 비교해 적합도 점수를 계산합니다.

점수(0~100) = 기술 스택 일치 60 + 경력 조건 20 + 희망 직무 10 + 희망 지역 10
LLM 없이 계산하므로 매일 전체 사용자 x 전체 공고를 돌려도 비용이 들지 않습니다.

profile 형식 (BE의 내 정보와 맞추면 됩니다)
  {
    "skills": ["Python", "AWS", ...],
    "years": 0,                       # 경력 연차, 신입은 0
    "desired_roles": ["백엔드", "AI"],  # 제목에 포함되는지로 판단
    "locations": ["서울", "경기"],
    "wish_companies": ["당근", "토스"]  # (선택) 희망 기업. F-07 연계: 이 회사 공고를 우선 추천
  }

희망 기업 공고는 정렬할 때만 WISH_BONUS 점을 더해 위로 올리고 wishCompany: true 를 붙입니다.
화면에 보이는 score(적합도)는 그대로 둡니다.
"""
import re
import time

from .company import _norm
from .skills import job_skills, normalize_skill

WEIGHTS = {"skills": 60, "experience": 20, "role": 10, "location": 10}
WISH_BONUS = 15  # 희망 기업 공고를 정렬에서 올리는 정도 (적합도가 아주 낮은 공고까지 맨 위로 오지는 않게)


def experience_fit(requirement, years):
    """공고 경력 조건과 내 연차가 맞는 정도 (0.0~1.0)."""
    req = (requirement or "").replace(" ", "")
    if not req or "무관" in req:
        return 1.0
    if "신입" in req and years == 0:
        return 1.0
    nums = [int(n) for n in re.findall(r"\d+", req)]
    if "경력" in req and nums:
        low = nums[0]
        high = nums[1] if len(nums) > 1 else None
        if years >= low and (high is None or years <= high):
            return 1.0
        if years < low:
            # 1년 모자라면 0.5, 그 이상 모자라면 0
            return 0.5 if low - years <= 1 else 0.0
        return 0.7  # 요구보다 경력이 많은 경우
    if "경력" in req:
        return 1.0 if years > 0 else 0.3
    if "신입" in req:
        return 0.5  # 신입 공고에 경력자
    return 0.5


def score_job(profile, job):
    """공고 하나의 적합도와 일치·부족 기술."""
    mine = {normalize_skill(s).lower(): normalize_skill(s) for s in profile.get("skills", [])}
    required = job_skills(job)
    matched = [s for s in required if s.lower() in mine]
    missing = [s for s in required if s.lower() not in mine]
    skill_ratio = len(matched) / len(required) if required else 0.5

    title = job.get("title", "")
    roles = profile.get("desired_roles") or []
    role_ok = not roles or any(r.lower() in title.lower() for r in roles)
    locs = profile.get("locations") or []
    loc_ok = not locs or any(l in job.get("location", "") for l in locs)

    score = (
        WEIGHTS["skills"] * skill_ratio
        + WEIGHTS["experience"] * experience_fit(job.get("experience"), profile.get("years", 0))
        + WEIGHTS["role"] * (1 if role_ok else 0)
        + WEIGHTS["location"] * (1 if loc_ok else 0)
    )
    return {
        "id": job.get("id"),
        "score": round(score),
        "matchedSkills": matched,
        "missingSkills": missing,
    }


def recommend(profile, jobs, limit=20, now=None):
    """마감되지 않은 공고를 적합도 순으로 정렬해 돌려줍니다. 각 항목은 공고 + 점수 정보입니다."""
    now = int(now if now is not None else time.time())
    wishes = [_norm(c) for c in profile.get("wish_companies") or [] if _norm(c)]
    results = []
    for job in jobs:
        expires = job.get("expiresAt") or 0
        if expires and expires < now:
            continue  # 기획안 F-02 예외: 마감된 공고는 추천 제외
        company = _norm(job.get("company"))
        wish = bool(company) and any(w in company for w in wishes)
        results.append({**job, **score_job(profile, job), "wishCompany": wish})
    # 희망 기업은 WISH_BONUS만큼 올리고, 점수가 같으면 마감이 가까운 공고를 먼저
    results.sort(key=lambda j: (-(j["score"] + (WISH_BONUS if j["wishCompany"] else 0)),
                                j.get("expiresAt") or float("inf")))
    return results[:limit]
