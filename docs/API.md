# 모아잡 AI 서버 API 명세

> 백엔드 담당용. AI 파트(moajob_AI)가 제공하는 HTTP API입니다.
> 서버를 띄운 뒤 `http://127.0.0.1:8000/docs` 를 열면 같은 내용을 화면에서 보고 바로 시험해 볼 수 있습니다.

## 1. 구조

```
프론트 (S3 + CloudFront)
   ↓
백엔드 서버 (EC2) ──HTTP, JSON──▶ AI 서버 (FastAPI, 같은 EC2의 127.0.0.1:8000) ──▶ Claude API
                                     └─ DynamoDB moajob-jobs (공고 조회)
```

- 백엔드는 어떤 언어든 상관없습니다. JSON으로 HTTP 요청만 보내면 됩니다.
- AI 서버는 밖으로 열지 않습니다 (보안 그룹에서 8000번을 열지 않음). 백엔드만 내부 주소로 부릅니다.
- 공고 수집은 AI 쪽 Lambda `moajob-collector`가 매일 03:00(KST)에 DynamoDB `moajob-jobs`에 넣습니다.

## 2. 공통 규칙

| 항목 | 내용 |
|---|---|
| 기본 주소 | `http://127.0.0.1:8000` |
| 형식 | 요청·응답 모두 `Content-Type: application/json` (UTF-8) |
| 인증 | 없음 (내부 호출 전용) |
| 에러 | 항상 `{"error": "메시지"}` 모양 |
| 400 | 요청 형식 오류 (필수 필드 없음, 타입 틀림) |
| 404 | 없는 경로 또는 없는 공고 |
| 502 | Claude 호출 실패 (API 키 없음, 거절, 응답 잘림 등). 재시도 가능 |
| 타임아웃 | `/ai/resume`, `/ai/portfolio`는 Claude를 불러서 **수십 초** 걸립니다. 백엔드 HTTP 클라이언트 타임아웃은 **120초** 정도로 두세요. 앞단에 ALB를 쓰면 유휴 제한 시간(기본 60초)도 늘려야 합니다. |

## 3. 공통 데이터

### Profile (내 정보)

추천과 이력서 수정에 씁니다. 백엔드 회원 정보에서 만들어 넘겨 주세요.

| 필드 | 타입 | 필수 | 설명 |
|---|---|---|---|
| name | string | | 이름 |
| skills | string[] | 권장 | 보유 기술. 예: `["Python", "AWS", "React"]`. 표기가 달라도(`react`, `리액트`) AI가 맞춰 줍니다 |
| years | int | | 경력 연수. 신입은 0 |
| desired_roles | string[] | | 희망 직무. 예: `["백엔드", "AI"]` |
| locations | string[] | | 희망 지역. 예: `["서울", "경기"]` |
| wish_companies | string[] | | 희망 기업. 예: `["당근", "토스"]`. 추천에서 이 회사 공고를 위로 올립니다 (F-07 연계) |

다른 필드를 더 넣어도 됩니다 (무시하지 않고 이력서 수정 때 참고 자료로 씁니다).

### Job (공고)

DynamoDB `moajob-jobs`의 한 줄과 같습니다. 백엔드가 공고를 넘길 때는 `GET /jobs/{id}` 응답이나 DynamoDB 항목을 그대로 넘기면 됩니다.

| 필드 | 타입 | 설명 |
|---|---|---|
| id | string | 예: `jumpit#55644284`, `gh#coupang#7012345` (`#` 포함) |
| title, company, location | string | |
| experience | string | 예: `신입`, `경력 3년 이상` |
| skills | string[] | 요구 기술 |
| description | string | 본문 (점핏 공고는 빈 값) |
| requirements, preferred | string[] | 자격 요건, 우대 사항 (AI 분석된 공고만) |
| url, source | string | 원문 주소, 출처 |
| expiresAt | int | 마감 시각(유닉스 초). 0이면 상시 채용 |

## 4. 경로

### GET /health

서버 상태 확인.

```json
{"status": "ok", "llm": true}
```

`llm`이 `false`면 API 키가 안 들어간 것입니다 (추천·조회는 되지만 이력서·포트폴리오는 502).

### GET /jobs/{id}

공고 상세 (화면용 필드 이름. 프론트가 바뀌면 같이 맞춤). id의 `#`은 `%23`으로 인코딩합니다. 예: `GET /jobs/jumpit%2355644284`

응답: 프론트 화면용 공고 1건 (`id, company, title, fitScore, matchedSkills, missingSkills, location, career, deadline, source, sourceUrl, jobType, skills, description, requirements, preferred, postedAt, collectedAt`). 없으면 404.

### GET /recommendations, GET /dashboard (지금 데모 사이트용, 바뀔 수 있음)

지금 AWS에 올라간 데모 프론트가 쓰는 맞춤 공고 목록과 대시보드입니다. 로그인이 없어서 데모 프로필로 계산합니다.
프론트를 그대로 쓸지는 아직 정해지지 않아서, 백엔드는 이 두 경로에 기대지 말고
로그인 사용자 기준인 아래 `POST /ai/recommend`를 기본으로 써 주세요. 응답 모양이 필요한 대로 바뀌어야 하면 AI 쪽에서 맞춰 드립니다.

### POST /ai/recommend — 맞춤 공고 (F-03)

요청

```json
{
  "profile": {"skills": ["Python", "AWS"], "years": 0, "desired_roles": ["백엔드"], "locations": ["서울"]},
  "limit": 20
}
```

| 필드 | 필수 | 설명 |
|---|---|---|
| profile | O | Profile |
| limit | | 1~200, 기본 20 |
| jobs | | Job[]. 비우면 DynamoDB 공고 전체에서 고릅니다 |

응답

```json
{
  "count": 20,
  "jobs": [
    {"id": "jumpit#55644284", "title": "...", "company": "...", "score": 90,
     "matchedSkills": ["Python"], "missingSkills": ["Docker"], "...": "공고의 나머지 필드"}
  ]
}
```

- `score`: 0~100 적합도 (기술 60, 경력 20, 직무 10, 지역 10)
- `wishCompany`: 희망 기업(`wish_companies`) 공고면 `true`. 화면에 "희망 기업" 표시를 달 때 쓰세요.
- 마감된 공고는 빠지고, 점수 높은 순 → 마감 가까운 순으로 정렬됩니다. 희망 기업 공고는 정렬할 때만 15점을 더해 위로 올립니다 (`score` 값은 그대로).
- Claude를 부르지 않아 빠릅니다 (1초 안쪽).

### POST /ai/resume — 공고 맞춤 이력서 수정 (F-04, Claude, 수십 초)

요청

```json
{
  "job": {"id": "jumpit#55644284", "title": "...", "company": "...", "description": "...", "skills": ["Python"]},
  "profile": {"name": "홍길동", "skills": ["Python", "AWS"], "years": 0},
  "resumeText": "이력서 원문 (텍스트 또는 마크다운)"
}
```

| 필드 | 필수 | 설명 |
|---|---|---|
| job | O | Job. `GET /jobs/{id}` 응답을 그대로 넣어도 됩니다 |
| profile | O | Profile |
| resumeText | O | 이력서 본문 텍스트. PDF면 백엔드가 텍스트로 뽑아서 넘겨 주세요 |

응답

```json
{
  "tailoredResume": "# 홍길동\n...(마크다운)",
  "changes": [{"section": "프로젝트", "before": "원문", "after": "수정문", "reason": "이유"}],
  "emphasizedSkills": ["Python"],
  "missingRequirements": ["Kubernetes 운영 경험"],
  "unverifiedSkills": []
}
```

- 사용자가 등록하지 않은 경력·기술은 만들어 넣지 않습니다 (기획안 F-04 제약).
- `unverifiedSkills`가 비어 있지 않으면, 이력서·프로필에 없던 기술이 결과에 들어갔다는 뜻입니다. 화면에 경고를 띄워 주세요.

### POST /ai/portfolio — 포트폴리오 피드백 (F-05, Claude, 수십 초)

요청

```json
{"portfolioText": "포트폴리오 본문 (README 등)", "job": {"...": "목표 공고 (선택)"}}
```

또는 GitHub 링크만 넘겨도 됩니다. 공개 저장소의 README를 읽어 평가합니다.

```json
{"portfolioUrl": "https://github.com/아이디/저장소"}
```

| 필드 | 필수 | 설명 |
|---|---|---|
| portfolioText | 둘 중 하나 | 포트폴리오 본문. 노션은 텍스트로 내보내 넣어 주세요 |
| portfolioUrl | 둘 중 하나 | 공개 GitHub 저장소 주소. `https://github.com/아이디`만 주면 프로필 README를 읽습니다. 둘 다 주면 합쳐서 봅니다 |
| job | | 목표 공고 |

응답

```json
{
  "scores": {
    "project_description": {"score": 4, "evidence": "근거"},
    "tech_rationale": {"score": 3, "evidence": "근거"},
    "problem_solving": {"score": 2, "evidence": "근거"},
    "documentation": {"score": 4, "evidence": "근거"}
  },
  "strengths": ["..."],
  "improvements": ["..."],
  "suggestions": [{"target": "고칠 부분", "suggestion": "이렇게"}]
}
```

- 점수는 1~5. 항목: 프로젝트 설명, 기술 선택 근거, 문제 해결 경험, 문서화 수준.
- `job`을 넣으면 그 공고 기준으로 평가합니다.
- `portfolioUrl`을 썼으면 응답에 `"source": "아이디/저장소"`가 붙습니다.
- 비공개 저장소·없는 주소면 400. GitHub는 서버 하나당 시간당 60번까지 무료로 읽을 수 있습니다 (더 필요하면 `GITHUB_TOKEN` 환경변수).

### POST /ai/extract-text — 이력서·포트폴리오 파일에서 글 뽑기 (F-01, 빠름)

사용자가 올린 파일을 텍스트로 바꿉니다. 나온 `text`를 `/ai/resume`의 `resumeText`, `/ai/portfolio`의 `portfolioText`에 그대로 넣으면 됩니다.

요청: `multipart/form-data`, 필드 이름 `file`

```bash
curl -F "file=@이력서.pdf" http://127.0.0.1:8000/ai/extract-text
```

응답

```json
{"filename": "이력서.pdf", "type": "pdf", "text": "뽑은 글", "chars": 2310, "truncated": false}
```

- 지원 형식: PDF, Word(.docx), 한글(.hwp), .txt, .md. 10MB 이하.
- `text`는 30,000자까지 자릅니다 (`truncated: true`).
- 400이 나는 경우: 지원하지 않는 형식(.doc, .hwpx, 이미지), 스캔한 이미지 PDF(글자가 없음), 암호 걸린 파일. 사용자에게는 `error` 문구를 그대로 보여 주면 됩니다.

### POST /ai/companies — 희망 기업 준비도 (F-07, 빠름)

대시보드의 희망 기업 카드용입니다. Claude를 부르지 않아 1초 안쪽입니다.

요청

```json
{"companies": ["당근", "쿠팡"], "profile": {"skills": ["Python", "AWS"], "years": 0}}
```

| 필드 | 필수 | 설명 |
|---|---|---|
| companies | O | 회사 이름 1~10개. "(주)", 띄어쓰기는 무시하고, 이름이 포함되면 같은 회사로 봅니다 (예: "쿠팡" → "쿠팡로지스틱스서비스"도 포함) |
| profile | O | Profile |

응답

```json
{
  "companies": [
    {
      "company": "당근",
      "postingCount": 12,
      "openPostings": 9,
      "newPostings": 2,
      "readiness": 64,
      "topSkills": [{"name": "AWS", "count": 8, "ratio": 0.67, "have": true}],
      "missingSkills": ["Kotlin", "Kubernetes"],
      "sampleJobs": [{"id": "gh#daangn#123", "title": "...", "url": "https://..."}]
    }
  ]
}
```

- `readiness`: 0~100. 그 회사 공고에서 자주 요구하는 기술(상위 10개)을 요구 빈도로 가중해, 내가 가진 비율
- `postingCount`는 수집해 둔 과거·현재 공고 수, `openPostings`는 마감 안 된 공고 수, `newPostings`는 최근 7일 공고 수
- 공고가 없는 회사는 `postingCount: 0`, `readiness: 0`으로 옵니다

### POST /ai/company — 희망 기업 맞춤 준비 계획 (F-07, Claude, 20~40초)

요청

```json
{"company": "당근", "profile": {"skills": ["Python", "AWS"], "years": 0}, "resumeText": "(선택)", "portfolioText": "(선택)"}
```

응답: 위 `companies`의 한 항목과 같은 필드에 `plan`이 더해집니다.

```json
{
  "company": "당근", "readiness": 64, "topSkills": [], "missingSkills": [], "...": "...",
  "plan": {
    "summary": "한 문단 요약",
    "gaps": [{"skill": "Kotlin", "why": "백엔드 공고 대부분에서 요구", "priority": "high"}],
    "learningPlan": [{"title": "Kotlin + Spring 기초", "detail": "...", "weeks": 2}],
    "projectIdeas": ["..."],
    "resumeTips": ["..."],
    "portfolioTips": ["..."]
  }
}
```

- `priority`: `high` / `medium` / `low`
- 공고가 하나도 없는 회사면 400 `{"error": "'회사' 회사의 공고가 아직 없습니다..."}`
- 공고에 없는 회사 정보(연봉, 문화 등)는 만들어 내지 않습니다.

### POST /ai/analyze — 공고 정리 (F-02)

수집기용입니다. 백엔드가 직접 부를 일은 보통 없습니다.
요청 `{"jobs": [원본 공고, ...]}` → 응답 `{"jobs": [skills, requirements, preferred가 채워진 공고, ...]}`

## 5. EC2에서 띄우기 (백엔드 담당)

```bash
git clone https://github.com/moajob/moajob_AI.git && cd moajob_AI
docker build -t moajob-ai .
docker run -d --name moajob-ai --restart unless-stopped -p 127.0.0.1:8000:8000 \
  -e TABLE_NAME=moajob-jobs \
  -e AWS_REGION=ap-southeast-2 \
  -e ANTHROPIC_API_KEY='AI 담당에게 따로 받은 키' \
  moajob-ai
curl http://127.0.0.1:8000/health
```

- EC2에 `moajob-jobs` 테이블을 읽는 IAM 역할을 붙여 주세요 (`dynamodb:Scan`, `dynamodb:GetItem`).
- API 키는 코드·저장소·채팅에 남기지 말고 실행할 때만 넣어 주세요.
- 메모리: t3.micro(1GB)에서 백엔드와 같이 띄우면 빠듯할 수 있습니다. 부족하면 t3.small을 고려해 주세요.
- 코드 업데이트: `git pull && docker build -t moajob-ai . && docker rm -f moajob-ai` 후 위 `docker run`을 다시 실행.

## 6. 백엔드 연결 기준 (moajob_BE, 2026-12-07 명세)

- 백엔드는 `deploy/docker-compose.yml`에서 이 저장소를 `ai` 서비스로 빌드하고 `http://ai:8000`으로 부릅니다. AI 서버 포트는 밖으로 열지 않습니다.
- 백엔드가 읽는 필드는 `tests/test_be_contract.py`가 그대로 확인합니다. 응답 필드 이름·타입을 바꾸면 이 테스트가 깨지니, 바꾸기 전에 백엔드와 맞춰 주세요.
- 백엔드는 `GET /jobs/{id}` 응답을 그대로 `/ai/resume`, `/ai/portfolio`의 `job`으로 넘깁니다. AI는 원본 공고(`experience`)와 이 응답(`career`) 둘 다 받습니다.
- Profile 값이 `null`이어도 빈 값으로 받습니다.
- 사용자 입력 때문에 처리할 수 없으면(읽을 수 없는 파일, 공고 없는 회사, 비공개 GitHub) 400 `{"error": "..."}`. 백엔드는 이 문구를 사용자에게 그대로 보여 줍니다. 그 밖의 실패는 백엔드에서 502로 바뀝니다.

## 7. 정해야 할 것 (백엔드 ↔ AI)

- [ ] Profile 필드 이름을 백엔드 회원 정보와 맞추기 (다르면 AI 쪽에서 맞춰 드립니다)
- [x] 이력서 형식: 파일은 `/ai/extract-text`로 텍스트로 바꾼 뒤 넘기기
- [ ] LLM 응답 방식: 120초까지 기다리기 / 작업 id를 받고 나중에 조회하기
- [ ] 희망 기업 목록을 백엔드가 회원별로 저장 (AI는 회사 이름만 받습니다)
