"""모아잡 API Lambda: API Gateway(HTTP API)의 모든 경로를 이 함수 하나에 연결합니다.

  GET  /recommendations  -> 맞춤 공고 목록 (FE A6)
  GET  /dashboard        -> 메인 대시보드 (FE A23)
  GET  /jobs/{id}        -> 공고 상세 (FE 화면 4). id에 '#'이 있어 FE가 주소용으로 인코딩해 보냅니다
  POST /ai/analyze    {"jobs": [크롤링 원본, ...]}                   -> 공고 정리 (F-02, 크롤러 배치가 호출)
  POST /ai/recommend  {"profile": {...}, "limit": 20}             -> 맞춤 공고 (F-03)
  POST /ai/resume     {"job": {...}, "profile": {...}, "resumeText": "..."}  -> 이력서 수정 (F-04)
  POST /ai/portfolio  {"portfolioText": "...", "job": {...}(선택)}   -> 포트폴리오 피드백 (F-05)
  POST /ai/companies  {"companies": ["당근", ...], "profile": {...}}        -> 희망 기업 준비도 (F-07, 빠름)
  POST /ai/company    {"company": "당근", "profile": {...}, "resumeText"(선택), "portfolioText"(선택)} -> 희망 기업 준비 계획 (F-07, LLM)
  POST /ai/extract-text {"filename": "이력서.pdf", "fileBase64": "..."}  -> 파일에서 글 뽑기 (F-01)

환경변수
  TABLE_NAME        : 공고 DynamoDB 테이블 (추천에서 사용, 수집기와 같은 테이블)
  ANTHROPIC_API_KEY : 이력서·포트폴리오 기능에서 사용
  MOAJOB_MODEL      : (선택) 모델 바꾸기
"""
import base64
import binascii
import json
from urllib.parse import unquote

from moajob_ai.analyze import enrich_job
from moajob_ai.company import company_overview, company_plan
from moajob_ai.extract import extract_text
from moajob_ai.frontend_api import dashboard_response, job_detail_response, recommendations_response
from moajob_ai.llm import LLMError
from moajob_ai.portfolio import review_portfolio
from moajob_ai.recommend import recommend
from moajob_ai.resume import tailor_resume
from moajob_ai.store import load_job, load_jobs  # noqa: F401 (테스트에서 바꿔 끼움)


class NotFound(Exception):
    pass


HEADERS = {
    "Content-Type": "application/json; charset=utf-8",
    "Access-Control-Allow-Origin": "*",
}


def _reply(status, body):
    return {"statusCode": status, "headers": HEADERS, "body": json.dumps(body, ensure_ascii=False)}


def handle(method, path, body):
    if method == "GET" and path.endswith("/recommendations"):
        return recommendations_response(load_jobs())
    if method == "GET" and path.endswith("/dashboard"):
        return dashboard_response(load_jobs())
    if method == "GET" and "/jobs/" in path:
        job_id = unquote(path.split("/jobs/", 1)[1])
        job = load_job(job_id) if job_id else None
        if not job:
            raise NotFound(path)
        return job_detail_response(job)
    if method != "POST":
        raise NotFound(path)
    if path.endswith("/analyze"):
        return {"jobs": [enrich_job(raw) for raw in body["jobs"]]}
    if path.endswith("/recommend"):
        jobs = body.get("jobs") or load_jobs()
        result = recommend(body["profile"], jobs, limit=int(body.get("limit", 20)))
        return {"count": len(result), "jobs": result}
    if path.endswith("/resume"):
        return tailor_resume(body["job"], body["profile"], body["resumeText"])
    if path.endswith("/portfolio"):
        return review_portfolio(body.get("portfolioText", ""), body.get("job"),
                                 portfolio_url=body.get("portfolioUrl", ""))
    if path.endswith("/companies"):
        jobs = load_jobs()
        return {"companies": [company_overview(c, body["profile"], jobs) for c in body["companies"]]}
    if path.endswith("/company"):
        return company_plan(body["company"], body["profile"], load_jobs(),
                            body.get("resumeText", ""), body.get("portfolioText", ""))
    if path.endswith("/extract-text"):
        try:
            data = base64.b64decode(body["fileBase64"], validate=True)
        except binascii.Error:
            raise ValueError("fileBase64 가 올바른 base64가 아닙니다.")
        return extract_text(body.get("filename", ""), data)
    raise NotFound(path)


def lambda_handler(event, context):
    path = event.get("rawPath") or event.get("path") or ""
    method = (event.get("requestContext", {}).get("http", {}).get("method")
              or event.get("httpMethod") or "POST")
    try:
        body = json.loads(event.get("body") or "{}")
        return _reply(200, handle(method, path, body))
    except NotFound:
        return _reply(404, {"error": "없는 경로이거나 찾을 수 없는 공고입니다."})
    except (KeyError, ValueError) as e:
        return _reply(400, {"error": f"요청 형식이 올바르지 않습니다: {e}"})
    except LLMError as e:
        return _reply(502, {"error": str(e)})
