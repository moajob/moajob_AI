"""F-04 공고 맞춤 이력서 수정.

입력: 공고(job), 내 정보(profile), 기존 이력서 텍스트(resume_text)
출력: 수정된 이력서(마크다운), 바뀐 부분 목록, 강조한 기술, 내가 갖추지 못한 요구사항
제약: 사용자가 등록하지 않은 경력·기술은 만들어 넣지 않음
      -> 프롬프트로 막고, 결과를 skills 사전으로 한 번 더 검사합니다(unverifiedSkills).
"""
import json

from . import llm
from .skills import extract_skills, job_skills, normalize_skill

SYSTEM = """당신은 개발자 취업 준비생의 이력서를 공고에 맞게 다듬는 첨삭가입니다.

규칙:
- 이력서와 내 정보에 실제로 있는 경험·기술·수치만 사용합니다. 없는 회사, 프로젝트, 기술, 성과, 숫자를 새로 만들지 않습니다.
- 공고와 관련된 경험을 앞쪽으로 옮기고, 공고의 표현에 맞춰 문장을 다듬고, 관련 없는 내용은 줄입니다.
- 공고가 요구하지만 지원자에게 근거가 없는 항목은 이력서에 넣지 말고 missing_requirements 에 적습니다.
- 이력서 본문은 한국어 마크다운으로 씁니다.
- changes 에는 실제로 바꾼 곳만, 원문(before)과 수정문(after)과 이유를 짧게 적습니다."""

SCHEMA = {
    "type": "object",
    "properties": {
        "tailored_resume": {"type": "string"},
        "changes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "section": {"type": "string"},
                    "before": {"type": "string"},
                    "after": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["section", "before", "after", "reason"],
                "additionalProperties": False,
            },
        },
        "emphasized_skills": {"type": "array", "items": {"type": "string"}},
        "missing_requirements": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["tailored_resume", "changes", "emphasized_skills", "missing_requirements"],
    "additionalProperties": False,
}


def _job_summary(job):
    """공고 요약. 원본 공고(experience)와 GET /jobs/{id} 응답(career) 둘 다 받습니다.

    백엔드는 GET /jobs/{id} 로 받은 공고를 그대로 /ai/resume, /ai/portfolio 의 job 으로 넘깁니다.
    """
    fields = [
        ("회사", job.get("company")),
        ("공고 제목", job.get("title")),
        ("기술 스택", ", ".join(job_skills(job))),
        ("경력 조건", job.get("experience") or job.get("career")),
        ("학력", job.get("education")),
        ("근무지", job.get("location")),
        ("자격 요건", "; ".join(job.get("requirements") or [])),
        ("우대 사항", "; ".join(job.get("preferred") or [])),
        ("상세 내용", job.get("description")),  # 수집기가 상세 요강을 저장하면 함께 씁니다
    ]
    return "\n".join(f"{k}: {v}" for k, v in fields if v)


def find_unverified_skills(tailored_resume, profile, resume_text):
    """수정본에 새로 나타난 기술 중 내 정보·원본 이력서 어디에도 없는 것."""
    known = {normalize_skill(s).lower() for s in profile.get("skills", [])}
    known |= {s.lower() for s in extract_skills(resume_text)}
    return [s for s in extract_skills(tailored_resume) if s.lower() not in known]


def tailor_resume(job, profile, resume_text, client=None):
    user = (
        "<job>\n" + _job_summary(job) + "\n</job>\n\n"
        "<profile>\n" + json.dumps(profile, ensure_ascii=False, indent=1) + "\n</profile>\n\n"
        "<resume>\n" + resume_text + "\n</resume>\n\n"
        "위 공고에 맞춰 이력서를 수정해 주세요."
    )
    result = llm.ask_json(SYSTEM, user, SCHEMA, effort="high", client=client)
    return {
        "tailoredResume": result["tailored_resume"],
        "changes": result["changes"],
        "emphasizedSkills": result["emphasized_skills"],
        "missingRequirements": result["missing_requirements"],
        # 비어 있지 않으면 FE에서 "근거 없는 기술이 들어갔을 수 있음" 경고를 띄웁니다.
        "unverifiedSkills": find_unverified_skills(result["tailored_resume"], profile, resume_text),
    }
