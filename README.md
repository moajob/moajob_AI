# moajob_AI

모아잡의 AI 파트입니다. 기획안 기능 명세 중 아래를 맡습니다.

| 기능 | 파일 | LLM 사용 |
|---|---|---|
| F-02 공고 분석 (크롤링 본문 → 저장 항목) | `moajob_ai/analyze.py`, `moajob_ai/skills.py` | 공고당 1회, effort low |
| F-03 맞춤 공고 추천 (적합도 점수, 일치·부족 기술) | `moajob_ai/recommend.py` | 안 씀 |
| F-04 공고 맞춤 이력서 수정 | `moajob_ai/resume.py` | 씀 |
| F-05 포트폴리오 피드백 | `moajob_ai/portfolio.py` | 씀 |

F-07(희망 기업 맞춤 설계)은 2차 범위라 아직 넣지 않았습니다. `recommend.py`의 부족 기술 계산을 기업별 공고에 모아 쓰면 됩니다.

## 구조

```
크롤러(수집) ──POST /ai/analyze──▶ 정리된 공고 ──▶ DynamoDB jobs 테이블
                                                    │
FE ──POST /ai/recommend {profile}──────────────────▶ 적합도 순 공고
FE ──POST /ai/resume {job, profile, resumeText}────▶ 수정 이력서 + 바뀐 부분
FE ──POST /ai/portfolio {portfolioText, job?}──────▶ 항목별 점수 + 피드백
```

`lambda_function.py` 하나를 API Gateway(HTTP API)의 `POST /ai/{proxy+}`에 연결합니다.

## 데이터 형식

크롤러가 `/ai/analyze`에 넘길 공고 원본 (최소 필드):

```json
{"id": "wanted#12345", "source": "wanted", "url": "https://...", "title": "백엔드 개발자",
 "company": "모아테크", "description": "상세 요강 전체 텍스트"}
```

돌려받는 항목은 기존 `jobs` 테이블 필드(`title, company, location, experience, keywords, postedAt, expiresAt` …)에 `skills, requirements, preferred, analyzedAt`이 더해진 형태라 조회 API(`jobs_api.py`)가 그대로 읽습니다. 마감일이 본문에 있으면 `expiresAt`도 채워 TTL로 자동 삭제됩니다.

추천에 쓰는 내 정보(BE와 맞출 부분):

```json
{"skills": ["Python", "AWS"], "years": 0, "desired_roles": ["백엔드", "AI"], "locations": ["서울"]}
```

추천 점수(0~100) = 기술 일치 60 + 경력 조건 20 + 희망 직무 10 + 희망 지역 10. 마감된 공고는 뺍니다.

## 이력서 수정의 안전장치

기획안 제약("등록하지 않은 경력·기술은 만들어 넣지 않음")을 두 겹으로 지킵니다.

1. 프롬프트에서 없는 경험·기술·수치를 만들지 못하게 하고, 근거 없는 요구사항은 `missingRequirements`로 따로 받습니다.
2. 수정본에서 기술 이름을 다시 뽑아 내 정보·원본 이력서에 없는 것을 `unverifiedSkills`로 돌려줍니다. FE는 이 값이 비어 있지 않으면 경고를 띄우면 됩니다.

## AWS에 한 번에 배포하기

AWS 콘솔 오른쪽 위(또는 왼쪽 아래)의 CloudShell을 열고 아래 한 줄을 붙여 넣습니다.

```bash
curl -sL https://raw.githubusercontent.com/moajob/moajob_AI/main/deploy/deploy.sh | bash
```

DynamoDB 테이블, Lambda, API Gateway(HTTP API), 프론트엔드(moajob_FE `feature/frontend-setup` 빌드)용 S3 웹사이트를 만들고 마지막에 주소를 보여 줍니다. 여러 번 실행해도 기존 자원을 업데이트만 합니다. 공고는 수집기 Lambda `moajob-collector`가 매일 03:00(KST)에 모읍니다(`moajob_ai/collector.py`). 쿠팡·크래프톤·당근·몰로코·센드버드가 공개한 채용 API(Greenhouse Job Board API)의 국내 개발 공고와, 개발자 채용 사이트 점핏의 공고 목록을 가져옵니다. 기업 목록은 `COMPANIES`에서 바꿉니다. 점핏은 공식 공개 API가 아니라 수업 데모용으로만 쓰며(하루 한 번, 페이지당 1초 간격), 수집기 환경변수 `JUMPIT_ENABLED=0`으로 끌 수 있습니다. 수집기에도 `ANTHROPIC_API_KEY`를 넣으면 새 공고의 자격 요건·우대 사항을 LLM으로 정리합니다(하루 최대 20건). 샘플 공고가 필요하면 `SEED=1`로 실행합니다.

프론트가 부르는 API(`moajob_FE/src/api/dto.ts` 형식):

| 경로 | 내용 |
|---|---|
| `GET /recommendations` | 맞춤 공고 목록 (A6) |
| `GET /dashboard` | 메인 대시보드 (A23) |
| `GET /jobs/{id}` | 공고 상세 (화면 4). id의 `#`은 `%23`으로 인코딩 |

로그인(F-01)이 아직 없어 `moajob_ai/frontend_api.py`의 `DEMO_PROFILE`로 추천합니다.

## 실행

```bash
pip install -r requirements-dev.txt
python -m pytest -q          # API 키 없이 도는 테스트
```

LLM 기능을 실제로 부르려면 `ANTHROPIC_API_KEY`가 필요합니다(Lambda 환경변수). 모델은 기본 `claude-opus-5-5`이고 `MOAJOB_MODEL`로 바꿀 수 있습니다.

Lambda 배포 패키지:

```bash
pip install -r requirements.txt -t build/ && cp -r moajob_ai lambda_function.py build/
cd build && zip -r ../ai_lambda.zip . && cd ..
```

| 환경변수 | 용도 |
|---|---|
| `TABLE_NAME` | 공고 테이블 (추천) |
| `ANTHROPIC_API_KEY` | 분석·이력서·포트폴리오 |
| `MOAJOB_MODEL` | (선택) 모델 바꾸기 |

Lambda 제한 시간은 이력서·포트폴리오 호출이 길 수 있어 60초 이상으로 잡아 주세요.
