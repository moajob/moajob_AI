"""F-03 맞춤 공고 추천: 내 정보와 공고를 비교해 적합도 점수를 계산합니다.

점수(0~100) = 기술 스택 일치 60 + 경력 조건 20 + 희망 직무 10 + 희망 지역 10
기술 점수 = 맞힌 기술 수 / (공고 요구 기술 수를 3~5로 묶은 값). 요구 기술이 적은 공고가 쉽게 만점이 되지 않게 합니다.
LLM 없이 계산하므로 매일 전체 사용자 x 전체 공고를 돌려도 비용이 들지 않습니다.

profile 형식 (BE의 내 정보와 맞추면 됩니다)
  {
    "skills": ["Python", "AWS", ...],
    "years": 0,                       # 경력 연차, 신입은 0
    "desired_roles": ["백엔드", "AI"],  # 제목에서 한글·영어 표기로 찾음 (ROLE_ALIASES)
    "locations": ["서울", "경기"],       # "Seoul", "판교" 같은 표기도 맞춤 (LOCATION_ALIASES)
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


# 기술 점수의 분모를 이 범위로 묶습니다. 공고가 요구 기술을 1개만 적었다고 만점이 되거나,
# 10개를 늘어놓았다고 3개를 맞혀도 점수가 바닥이 되는 일을 막습니다.
SKILL_DENOM_MIN = 3
SKILL_DENOM_MAX = 5
# 공고에서 기술을 하나도 못 뽑았을 때의 기술 비율. 내 기술이 있으면 근거가 없으니 낮게,
# 내 기술이 비어 있으면 모든 공고가 같은 출발선이 되게 중간값을 줍니다.
NO_JOB_SKILLS_RATIO = 0.2
NO_PROFILE_SKILLS_RATIO = 0.5

# 희망 직무 표기 -> 공고 제목에서 찾을 표기들 (한글·영어 제목 모두 잡기 위해)
ROLE_ALIASES = {
    "백엔드": ["백엔드", "backend", "back-end", "back end", "서버", "server"],
    "프론트엔드": ["프론트엔드", "프론트", "frontend", "front-end", "front end", "웹 개발", "web developer"],
    "풀스택": ["풀스택", "fullstack", "full-stack", "full stack"],
    "ai": ["ai", "인공지능", "머신러닝", "machine learning", "ml", "딥러닝", "deep learning", "llm"],
    "데이터": ["데이터", "data"],
    "모바일": ["모바일", "mobile", "android", "안드로이드", "ios", "앱 개발", "flutter"],
    "데브옵스": ["데브옵스", "devops", "sre", "인프라", "infra", "클라우드", "cloud", "platform"],
    "보안": ["보안", "security"],
    "게임": ["게임", "game"],
    "임베디드": ["임베디드", "embedded", "펌웨어", "firmware"],
    "qa": ["qa", "테스트", "sdet"],
}
_ROLE_KEYS = {"backend": "백엔드", "서버": "백엔드", "프론트": "프론트엔드", "frontend": "프론트엔드",
              "fullstack": "풀스택", "인공지능": "ai", "머신러닝": "ai", "ml": "ai", "data": "데이터",
              "앱": "모바일", "mobile": "모바일", "devops": "데브옵스", "인프라": "데브옵스", "클라우드": "데브옵스",
              "security": "보안", "game": "게임", "embedded": "임베디드"}

# 희망 지역 표기 -> 공고 지역에서 찾을 표기들
LOCATION_ALIASES = {
    "서울": ["서울", "seoul"],
    "경기": ["경기", "gyeonggi", "성남", "seongnam", "판교", "pangyo", "분당", "bundang", "수원", "suwon", "용인", "yongin",
           "안양", "고양", "화성", "하남"],
    "인천": ["인천", "incheon"],
    "부산": ["부산", "busan"],
    "대구": ["대구", "daegu"],
    "대전": ["대전", "daejeon"],
    "광주": ["광주", "gwangju"],
    "울산": ["울산", "ulsan"],
    "세종": ["세종", "sejong"],
    "제주": ["제주", "jeju"],
    "원격": ["원격", "재택", "remote", "wfh"],
}


def _aliases(word, table, keys=None):
    w = (word or "").strip().lower()
    if not w:
        return []
    key = (keys or {}).get(w, w)
    return table.get(key, [w])


def _contains(text, alias):
    """영문 짧은 표기(ai, ml, qa 등)는 단어 경계로, 나머지는 포함 여부로 찾습니다."""
    if re.fullmatch(r"[a-z0-9 .+#-]+", alias):
        return re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", text) is not None
    return alias in text


def role_match(roles, title):
    title = (title or "").lower()
    return any(_contains(title, a) for r in roles for a in _aliases(r, ROLE_ALIASES, _ROLE_KEYS))


def location_match(locs, location):
    location = (location or "").lower()
    return any(_contains(location, a) for l in locs for a in _aliases(l, LOCATION_ALIASES))


def skill_ratio(matched, required, has_profile_skills):
    if not has_profile_skills:
        return NO_PROFILE_SKILLS_RATIO
    if not required:
        return NO_JOB_SKILLS_RATIO
    denom = min(max(len(required), SKILL_DENOM_MIN), SKILL_DENOM_MAX)
    return min(len(matched) / denom, 1.0)


def score_job(profile, job):
    """공고 하나의 적합도와 일치·부족 기술."""
    mine = {normalize_skill(s).lower(): normalize_skill(s) for s in profile.get("skills") or [] if s}
    required = job_skills(job)
    matched = [s for s in required if s.lower() in mine]
    missing = [s for s in required if s.lower() not in mine]

    roles = [r for r in profile.get("desired_roles") or [] if r]
    role_ok = not roles or role_match(roles, job.get("title", ""))
    locs = [l for l in profile.get("locations") or [] if l]
    loc_ok = not locs or location_match(locs, job.get("location", ""))

    score = (
        WEIGHTS["skills"] * skill_ratio(matched, required, bool(mine))
        + WEIGHTS["experience"] * experience_fit(job.get("experience"), profile.get("years") or 0)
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
