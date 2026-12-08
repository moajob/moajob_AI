"""모아잡 AI 서버 (FastAPI). 백엔드 EC2에서 띄우는 용도입니다.

    uvicorn moajob_ai.server:app --host 0.0.0.0 --port 8000

경로와 응답은 Lambda(lambda_function.py)와 같습니다. 그래서 프론트와 백엔드는 주소만 바꾸면 됩니다.
실행 중에 http://<서버>:8000/docs 를 열면 요청·응답 형식을 보고 바로 시험해 볼 수 있습니다.

  GET  /health           -> 서버 상태 (EC2·로드밸런서 상태 확인용)
  GET  /recommendations  -> 맞춤 공고 목록 (FE A6)
  GET  /dashboard        -> 메인 대시보드 (FE A23)
  GET  /jobs/{id}        -> 공고 상세 (FE 화면 4). id의 '#'은 '%23'으로 인코딩해서 보냄
  POST /ai/analyze       -> 공고 정리 (F-02, 수집기가 호출)
  POST /ai/recommend     -> 맞춤 공고 (F-03)
  POST /ai/resume        -> 이력서 수정 (F-04, LLM, 수십 초 걸릴 수 있음)
  POST /ai/portfolio     -> 포트폴리오 피드백 (F-05, LLM, 수십 초 걸릴 수 있음)
  POST /ai/companies     -> 희망 기업 준비도 (F-07, LLM 없음, 빠름)
  POST /ai/company       -> 희망 기업 준비 계획 (F-07, LLM, 수십 초 걸릴 수 있음)
  POST /ai/extract-text  -> 이력서·포트폴리오 파일(PDF, docx, hwp, txt)에서 글 뽑기 (F-01, multipart)

환경변수: TABLE_NAME, AWS_REGION, ANTHROPIC_API_KEY, (선택) MOAJOB_MODEL, (선택) CORS_ORIGINS, (선택) GITHUB_TOKEN
"""
import os
from typing import Any

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import store
from .analyze import enrich_job
from .company import company_overview, company_plan
from .extract import MAX_BYTES, extract_text
from .frontend_api import dashboard_response, job_detail_response, recommendations_response
from .llm import LLMError
from .portfolio import review_portfolio
from .recommend import recommend
from .resume import tailor_resume

app = FastAPI(
    title="moajob AI",
    version="1.0.0",
    description="모아잡 AI 파트: 공고 분석, 맞춤 추천, 이력서 수정, 포트폴리오 피드백",
)

# 기본은 모든 출처 허용(Lambda와 같음). 백엔드만 부르게 하려면 CORS_ORIGINS에 쉼표로 주소를 넣으세요.
_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=_origins, allow_methods=["*"], allow_headers=["*"])


# ---------- 요청 형식 (/docs에 그대로 보입니다) ----------

class Profile(BaseModel):
    """추천·이력서 수정에 쓰는 내 정보. 백엔드 회원 정보와 맞출 부분입니다."""

    model_config = ConfigDict(extra="allow")
    name: str = ""
    skills: list[str] = Field(default_factory=list, examples=[["Python", "AWS"]])
    years: int = Field(0, description="경력 연수. 신입은 0")
    desired_roles: list[str] = Field(default_factory=list, examples=[["백엔드", "AI"]])
    locations: list[str] = Field(default_factory=list, examples=[["서울"]])
    wish_companies: list[str] = Field(default_factory=list, examples=[["당근"]],
                                      description="희망 기업. 추천에서 이 회사 공고를 위로 올립니다")

    @field_validator("name", "skills", "years", "desired_roles", "locations", "wish_companies", mode="before")
    @classmethod
    def _null_is_empty(cls, value, info):
        """백엔드가 빈 값을 null로 보내도 400이 아니라 빈 값으로 받습니다."""
        if value is None:
            return {"name": "", "years": 0}.get(info.field_name, [])
        return value


Job = dict[str, Any]  # 공고 한 건. 수집기·DynamoDB 필드를 그대로 받습니다.


class AnalyzeRequest(BaseModel):
    jobs: list[Job] = Field(description="크롤링 원본 공고 (id, source, url, title, company, description)")


class RecommendRequest(BaseModel):
    profile: Profile
    jobs: list[Job] | None = Field(None, description="비우면 DynamoDB의 공고 전체에서 고릅니다")
    limit: int = Field(20, ge=1, le=200)


class ResumeRequest(BaseModel):
    job: Job
    profile: Profile
    resumeText: str = Field(min_length=1)


class PortfolioRequest(BaseModel):
    portfolioText: str = Field("", description="portfolioText와 portfolioUrl 중 하나는 꼭 넣기")
    portfolioUrl: str = Field("", examples=["https://github.com/moajob/moajob_AI"],
                              description="공개 GitHub 저장소 주소. README를 읽어 평가합니다")
    job: Job | None = None


class CompaniesRequest(BaseModel):
    companies: list[str] = Field(min_length=1, max_length=10, examples=[["당근", "쿠팡"]])
    profile: Profile


class CompanyRequest(BaseModel):
    company: str = Field(min_length=1, examples=["당근"])
    profile: Profile
    resumeText: str = ""
    portfolioText: str = ""


# ---------- 에러 응답: Lambda와 같은 {"error": "..."} 모양 ----------

def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message})


@app.exception_handler(LLMError)
async def _llm_error(_: Request, exc: LLMError):
    return _error(502, str(exc))


@app.exception_handler(RequestValidationError)
async def _bad_request(_: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(p) for p in first.get("loc", []) if p != "body")
    return _error(400, f"요청 형식이 올바르지 않습니다: {where} {first.get('msg', '')}".strip())


@app.exception_handler(KeyError)
@app.exception_handler(ValueError)
async def _bad_value(_: Request, exc: Exception):
    return _error(400, f"요청 형식이 올바르지 않습니다: {exc}")


# ---------- 경로 ----------
# LLM·DynamoDB 호출은 오래 걸리는 동기 함수라 'async def'가 아닌 'def'로 둡니다.
# 이렇게 하면 FastAPI가 별도 스레드에서 돌려서, 한 요청이 기다리는 동안 다른 요청도 처리합니다.

@app.get("/health", tags=["상태"])
def health():
    return {"status": "ok", "llm": bool(os.environ.get("ANTHROPIC_API_KEY"))}


@app.get("/recommendations", tags=["프론트"])
def get_recommendations():
    return recommendations_response(store.load_jobs())


@app.get("/dashboard", tags=["프론트"])
def get_dashboard():
    return dashboard_response(store.load_jobs())


@app.get("/jobs/{job_id:path}", tags=["프론트"])
def get_job(job_id: str):
    job = store.load_job(job_id)
    if not job:
        return _error(404, "없는 경로이거나 찾을 수 없는 공고입니다.")
    return job_detail_response(job)


@app.post("/ai/analyze", tags=["AI"])
def analyze(req: AnalyzeRequest):
    return {"jobs": [enrich_job(raw) for raw in req.jobs]}


@app.post("/ai/recommend", tags=["AI"])
def recommend_jobs(req: RecommendRequest):
    jobs = req.jobs or store.load_jobs()
    result = recommend(req.profile.model_dump(), jobs, limit=req.limit)
    return {"count": len(result), "jobs": result}


@app.post("/ai/resume", tags=["AI"])
def resume(req: ResumeRequest):
    return tailor_resume(req.job, req.profile.model_dump(), req.resumeText)


@app.post("/ai/portfolio", tags=["AI"])
def portfolio(req: PortfolioRequest):
    return review_portfolio(req.portfolioText, req.job, portfolio_url=req.portfolioUrl)


@app.post("/ai/companies", tags=["AI"])
def companies(req: CompaniesRequest):
    jobs = store.load_jobs()
    profile = req.profile.model_dump()
    return {"companies": [company_overview(c, profile, jobs) for c in req.companies]}


@app.post("/ai/company", tags=["AI"])
def company(req: CompanyRequest):
    return company_plan(req.company, req.profile.model_dump(), store.load_jobs(), req.resumeText, req.portfolioText)


@app.post("/ai/extract-text", tags=["AI"])
def extract(file: UploadFile = File(description="PDF, Word(.docx), 한글(.hwp), .txt, .md / 10MB 이하")):
    data = file.file.read(MAX_BYTES + 1)
    return extract_text(file.filename or "", data)
