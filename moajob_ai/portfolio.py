"""F-05 포트폴리오 피드백.

입력: 포트폴리오 텍스트(README, 노션 내보내기 등) 또는 GitHub 저장소 링크, 선택으로 목표 공고
처리: 프로젝트 설명, 기술 선택 근거, 문제 해결 경험, 문서화 수준을 1~5점으로 평가
출력: 항목별 점수와 강점, 보완점, 수정 제안

GitHub 링크는 README를 직접 가져옵니다 (github.py). 노션 등 다른 링크는 텍스트로 바꿔 넘겨 주세요.
"""
from . import llm
from .github import fetch_readme
from .resume import _job_summary

CRITERIA = {
    "project_description": "프로젝트 설명 (무엇을, 왜 만들었는지)",
    "tech_rationale": "기술 선택 근거",
    "problem_solving": "문제 해결 경험",
    "documentation": "문서화 수준",
}

SYSTEM = """당신은 개발자 채용 담당자의 눈으로 신입·주니어의 포트폴리오를 검토합니다.

다음 네 항목을 각각 1~5점으로 평가하고, 점수마다 포트폴리오의 구체적인 부분을 근거로 듭니다.
""" + "\n".join(f"- {k}: {v}" for k, v in CRITERIA.items()) + """

목표 공고가 주어지면 그 공고 기준으로 무엇이 돋보이고 무엇이 부족한지 봅니다.
포트폴리오에 없는 내용을 있다고 가정하지 않습니다. 제안은 지원자가 바로 고칠 수 있게 구체적으로 씁니다. 모든 답은 한국어로 씁니다."""

_SCORE = {
    "type": "object",
    "properties": {
        "score": {"type": "integer"},
        "evidence": {"type": "string"},
    },
    "required": ["score", "evidence"],
    "additionalProperties": False,
}

SCHEMA = {
    "type": "object",
    "properties": {
        "scores": {
            "type": "object",
            "properties": {k: _SCORE for k in CRITERIA},
            "required": list(CRITERIA),
            "additionalProperties": False,
        },
        "strengths": {"type": "array", "items": {"type": "string"}},
        "improvements": {"type": "array", "items": {"type": "string"}},
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "suggestion": {"type": "string"},
                },
                "required": ["target", "suggestion"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["scores", "strengths", "improvements", "suggestions"],
    "additionalProperties": False,
}


def review_portfolio(portfolio_text="", job=None, client=None, portfolio_url=""):
    source = None
    if portfolio_url:
        readme = fetch_readme(portfolio_url)
        source = readme["repo"]
        portfolio_text = (portfolio_text + "\n\n" if portfolio_text else "") + readme["text"]
    if not (portfolio_text or "").strip():
        raise ValueError("portfolioText 나 portfolioUrl 중 하나는 있어야 합니다.")
    user = "<portfolio>\n" + portfolio_text + "\n</portfolio>\n\n"
    if job:
        user += "<target_job>\n" + _job_summary(job) + "\n</target_job>\n\n"
    user += "포트폴리오를 평가하고 피드백해 주세요."
    result = llm.ask_json(SYSTEM, user, SCHEMA, effort="high", client=client)
    # 스키마로는 1~5 범위를 강제할 수 없어 여기서 맞춥니다.
    for item in result["scores"].values():
        item["score"] = max(1, min(5, int(item["score"])))
    if source:
        result["source"] = source
    return result
