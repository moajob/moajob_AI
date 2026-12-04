"""F-02 공고 분석 (크롤링 버전): 크롤러가 긁어온 공고 본문을 기획안의 저장 항목으로 정리합니다.

크롤러(수집 담당)는 공고마다 최소한 아래만 넘겨 주면 됩니다.
  {"id": "wanted#12345", "source": "wanted", "url": "...", "title": "...",
   "company": "...", "description": "상세 요강 전체 텍스트"}

enrich_job() 이 돌려주는 항목은 기존 DynamoDB 형식(saramin_collector.py와 같은 필드)에
requirements, preferred, skills 를 더한 것이라 jobs_api.py와 추천(recommend.py)이 그대로 씁니다.

비용: 공고 1건당 짧은 호출 1번이고 effort low 로 돌립니다. 이미 분석한 id는 건너뛰도록
배치 쪽에서 analyzedAt 필드를 확인하세요.
"""
import time
from datetime import datetime, timedelta, timezone

from . import llm
from .skills import extract_skills, normalize_skill

KST = timezone(timedelta(hours=9))

SYSTEM = """당신은 개발자 채용 공고에서 정보를 뽑아 정리합니다.
공고 본문에 적힌 내용만 옮기고, 적혀 있지 않은 값은 빈 문자열이나 빈 목록으로 둡니다. 추측하지 않습니다.
- skills: 필수·우대에 나온 기술 이름 (언어, 프레임워크, DB, 클라우드, 도구)
- requirements: 자격 요건 항목들, preferred: 우대 사항 항목들 (원문 문장을 짧게)
- experience: "신입", "경력 3년 이상", "신입/경력", "경력무관" 처럼
- deadline: 마감일 YYYY-MM-DD, 상시채용이나 채용 시 마감이면 빈 문자열"""

SCHEMA = {
    "type": "object",
    "properties": {
        "company": {"type": "string"},
        "title": {"type": "string"},
        "skills": {"type": "array", "items": {"type": "string"}},
        "requirements": {"type": "array", "items": {"type": "string"}},
        "preferred": {"type": "array", "items": {"type": "string"}},
        "location": {"type": "string"},
        "experience": {"type": "string"},
        "jobType": {"type": "string"},
        "deadline": {"type": "string"},
    },
    "required": [
        "company", "title", "skills", "requirements", "preferred",
        "location", "experience", "jobType", "deadline",
    ],
    "additionalProperties": False,
}


def deadline_to_timestamp(deadline):
    """'2026-12-31' -> 그날 23:59:59 KST 의 유닉스 시각. 형식이 다르면 0."""
    try:
        day = datetime.strptime(deadline.strip(), "%Y-%m-%d")
    except (AttributeError, ValueError):
        return 0
    return int(day.replace(hour=23, minute=59, second=59, tzinfo=KST).timestamp())


def enrich_job(raw, client=None, now=None):
    """크롤링 원본 1건 -> 저장용 항목."""
    text = f"제목: {raw.get('title', '')}\n회사: {raw.get('company', '')}\n\n{raw.get('description', '')}"
    info = llm.ask_json(SYSTEM, "<posting>\n" + text + "\n</posting>", SCHEMA,
                        effort="low", max_tokens=4000, client=client)

    skills = []
    for s in info["skills"] + extract_skills(raw.get("description", "")):
        name = normalize_skill(s)
        if name not in skills:
            skills.append(name)

    item = {
        **raw,
        "title": raw.get("title") or info["title"],
        "company": raw.get("company") or info["company"],
        "location": raw.get("location") or info["location"],
        "experience": raw.get("experience") or info["experience"],
        "jobType": raw.get("jobType") or info["jobType"],
        "keywords": ",".join(skills),  # jobs_api.py 검색이 이 필드를 봅니다
        "skills": skills,
        "requirements": info["requirements"],
        "preferred": info["preferred"],
        "postedAt": raw.get("postedAt") or int(now if now is not None else time.time()),
        "expiresAt": raw.get("expiresAt") or deadline_to_timestamp(info["deadline"]),
        "analyzedAt": int(now if now is not None else time.time()),
    }
    return item
