"""프론트엔드(moajob_FE)가 부르는 API 응답을 만듭니다.

FE의 src/api/dto.ts 형식에 맞춥니다.
  GET /recommendations  -> RecommendationDto {baseDate, jobs: JobDto[]}   (A6)
  GET /dashboard        -> DashboardDto {userName, newJobCount, todayJobs, closingJobs, targetCompanies}  (A23)
  GET /jobs/{id}        -> JobDetailDto (JobDto + 본문·자격 요건·우대 사항 등)  (화면 4. 공고 상세)

로그인(F-01)이 아직 없어 DEMO_PROFILE 하나로 추천합니다. BE에 회원 정보가 생기면
handler에서 로그인 사용자의 profile을 넘겨 주도록 바꾸면 됩니다.
"""
import time
from datetime import datetime, timedelta, timezone

from .recommend import recommend, score_job

KST = timezone(timedelta(hours=9))
DAY = 24 * 60 * 60

DEMO_PROFILE = {
    "name": "한결",
    "skills": ["Python", "PyTorch", "AWS", "SQL", "Git", "Linux"],
    "years": 0,
    "desired_roles": ["AI", "ML", "데이터", "백엔드"],
    "locations": ["서울", "경기"],
}

SOURCE_NAMES = {"saramin": "사람인", "wanted": "원티드", "jobkorea": "잡코리아", "sample": "샘플 데이터"}


def kst_date(ts):
    """유닉스 시각 -> 'YYYY-MM-DD' (한국 시간). 0이면 None(상시 채용)."""
    if not ts:
        return None
    return datetime.fromtimestamp(int(ts), KST).strftime("%Y-%m-%d")


def to_job_dto(job):
    """recommend() 결과 1건 -> FE JobDto."""
    url = job.get("url") or ""
    return {
        "id": job.get("id"),
        "company": job.get("company", ""),
        "title": job.get("title", ""),
        "fitScore": job.get("score", 0),
        "matchedSkills": job.get("matchedSkills", []),
        "missingSkills": job.get("missingSkills", []),
        "location": job.get("location", ""),
        "career": job.get("experience", ""),
        "deadline": kst_date(job.get("expiresAt")),
        "source": SOURCE_NAMES.get(job.get("source", ""), job.get("source", "")),
        "sourceUrl": url if url.startswith("http") else None,
        "saved": False,  # 관심 공고(F-08)는 BE 담당
    }


def recommendations_response(jobs, profile=None, now=None, limit=50):
    now = int(now if now is not None else time.time())
    ranked = recommend(profile or DEMO_PROFILE, jobs, limit=limit, now=now)
    return {"baseDate": kst_date(now), "jobs": [to_job_dto(j) for j in ranked]}


def dashboard_response(jobs, profile=None, now=None):
    profile = profile or DEMO_PROFILE
    now = int(now if now is not None else time.time())
    ranked = recommend(profile, jobs, limit=len(jobs) or 1, now=now)

    today_jobs = ranked[:4]
    closing = [j for j in ranked if j.get("expiresAt") and j["expiresAt"] - now <= 7 * DAY]
    closing.sort(key=lambda j: j["expiresAt"])
    new_count = sum(1 for j in ranked if j.get("postedAt", 0) >= now - DAY)

    return {
        "userName": profile.get("name", ""),
        "newJobCount": new_count,
        "todayJobs": [to_job_dto(j) for j in today_jobs],
        "closingJobs": [to_job_dto(j) for j in closing[:4]],
        "targetCompanies": [],  # 희망 기업(F-07)은 2차 범위
    }


def job_detail_response(job, profile=None):
    """공고 1건 -> FE JobDetailDto. 적합도는 지금 프로필 기준으로 다시 계산합니다."""
    scored = dict(job, **score_job(profile or DEMO_PROFILE, job))
    dto = to_job_dto(scored)
    dto.update({
        "jobType": job.get("jobType", ""),
        "education": job.get("education", ""),
        "salary": job.get("salary", ""),
        "skills": list(job.get("skills") or []),
        "description": job.get("description", ""),
        "requirements": list(job.get("requirements") or []),
        "preferred": list(job.get("preferred") or []),
        "postedAt": kst_date(job.get("postedAt")),
        "collectedAt": kst_date(job.get("collectedAt")),
    })
    return dto
