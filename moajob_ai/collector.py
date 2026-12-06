"""F-02 공고 수집: 두 곳에서 국내 개발 공고를 가져옵니다.

1) 기업 채용페이지 공개 API (Greenhouse Job Board API): 쿠팡, 크래프톤, 당근 등
2) 개발자 채용 사이트 점핏(jumpit.saramin.co.kr)의 공고 목록
   - 점핏 웹사이트가 목록을 그릴 때 부르는 주소를 그대로 씁니다. 공식 공개 API가 아니고
     이용약관상 자동 수집이 제한될 수 있어, 팀 결정(2026-12-04)에 따라 수업 데모용으로만 씁니다.
   - 하루 한 번, 페이지 사이 1초씩 쉬며, 목록만 읽고 상세 페이지는 긁지 않습니다.
   - JUMPIT_ENABLED=0 이면 끄고, JUMPIT_MAX_PAGES 로 양을 줄일 수 있습니다.

Greenhouse Job Board API는 기업이 자기 채용 공고를 외부에 보여 주라고 공개한 읽기 전용 API라
채용 사이트를 긁는 것과 달리 약관 문제가 없습니다.
  https://developers.greenhouse.io/job-board.html

처리: 기업별 공고 목록 → 개발 직군·국내 근무지만 남김 → 본문에서 기술·경력 조건 추출 → DynamoDB 저장
- 마감일이 없는 상시 채용이라 expiresAt 은 0(상시)이고, ttl 을 매번 2주 뒤로 미뤄
  기업이 공고를 내리면 2주 뒤 자동으로 사라집니다.
- ANALYZE_WITH_LLM=1 이고 ANTHROPIC_API_KEY 가 있으면 새 공고만 analyze.enrich_job 으로
  자격 요건·우대 사항까지 정리합니다 (한 번에 최대 LLM_LIMIT 건).
"""
import html
import json
import os
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone

from .skills import extract_skills, normalize_skill

DAY = 24 * 60 * 60

# token: Greenhouse 게시판 이름, name: 화면에 보여 줄 회사 이름
COMPANIES = [
    {"token": "coupang", "name": "쿠팡"},
    {"token": "krafton", "name": "크래프톤"},
    {"token": "daangn", "name": "당근"},
    {"token": "moloco", "name": "몰로코"},
    {"token": "sendbird", "name": "센드버드"},
]

DEV_TITLE = re.compile(
    r"engineer|developer|개발|엔지니어|programmer|프로그래머|data scien|데이터|machine learning|"
    r"\bml\b|\bai\b|backend|frontend|front-end|back-end|full.?stack|ios|android|devops|\bsre\b|"
    r"infra|security|보안|\bqa\b|research scientist|architect",
    re.I,
)
KOREA = re.compile(r"korea|seoul|서울|한국|pangyo|판교|seongnam|성남|busan|부산|대한민국|south korea", re.I)
# 제목에 개발 직군 말이 있어도 빼는 직무 (Sales Engineer도 영업)
NOT_DEV = re.compile(r"sales|marketing|recruit|account manager|영업|마케팅|채용 담당|legal|finance", re.I)
# 운영·기획·관리 직무. 단, 제목에 엔지니어·개발자·과학자 같은 말이 같이 있으면 개발 직군으로 봅니다.
# 예) 빼기: "데이터 분석 및 운영개선 담당자", "상품 데이터 운영 PMO", "Program Manager", "Security GRC"
#     남기기: "Security Engineer", "Data Scientist", "HR Technology Architect"
NON_DEV_ROLE = re.compile(
    r"담당자|운영|\bpmo\b|program manager|project manager|product manager|\bpm\b|business development|"
    r"strategy|investment|\bgrc\b|\brisk\b|물리보안|물류센터|운송|compliance|operations",
    re.I,
)
STRONG_DEV = re.compile(r"engineer|developer|개발|엔지니어|programmer|프로그래머|scientist|architect|연구원", re.I)


def fetch_board(token):
    url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
    req = urllib.request.Request(url, headers={"User-Agent": "moajob-collector/1.0 (student project)"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8")).get("jobs", [])


def html_to_text(content):
    """Greenhouse content 는 HTML이 한 번 더 이스케이프돼 있습니다."""
    text = html.unescape(html.unescape(content or ""))
    text = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<li[^>]*>", "- ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def guess_experience(title, text):
    blob = f"{title}\n{text}"
    if re.search(r"신입|new grad|entry[- ]level|graduate|intern|인턴", blob, re.I):
        return "신입" if not re.search(r"intern|인턴", blob, re.I) else "인턴"
    m = re.search(r"(\d+)\s*\+?\s*(?:년|years?)\s*(?:이상|of|\+)?", blob, re.I)
    if m and int(m.group(1)) <= 20:
        return f"경력 {m.group(1)}년 이상"
    if re.search(r"senior|staff|principal|lead|시니어|리드", title, re.I):
        return "경력"
    return "경력무관"


def to_timestamp(iso):
    try:
        return int(datetime.fromisoformat((iso or "").replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def to_item(company, job, now):
    text = html_to_text(job.get("content"))
    title = job.get("title", "")
    skills = []
    for s in extract_skills(title + "\n" + text):
        if s not in skills:
            skills.append(s)
    return {
        "id": f"gh#{company['token']}#{job['id']}",
        "source": f"{company['name']} 채용페이지",
        "url": job.get("absolute_url", ""),
        "title": title,
        "company": company["name"],
        "location": (job.get("location") or {}).get("name", ""),
        "jobType": "정규직" if not re.search(r"intern|인턴|contract|계약", title, re.I) else "인턴/계약",
        "experience": guess_experience(title, text),
        "education": "",
        "salary": "",
        "keywords": ",".join(skills),
        "skills": skills,
        "description": text[:6000],
        "postedAt": to_timestamp(job.get("first_published") or job.get("updated_at")) or now,
        "expiresAt": 0,  # 상시 채용
        "collectedAt": now,
        "ttl": now + 14 * DAY,
    }


def is_target(job):
    title = job.get("title", "")
    loc = (job.get("location") or {}).get("name", "")
    if not DEV_TITLE.search(title) or NOT_DEV.search(title) or not KOREA.search(loc):
        return False
    return not (NON_DEV_ROLE.search(title) and not STRONG_DEV.search(title))


def collect(companies=COMPANIES, now=None, fetch=fetch_board):
    """수집 결과를 (items, 기업별 통계)로 돌려줍니다. 한 기업이 실패해도 나머지는 계속합니다."""
    now = int(now if now is not None else time.time())
    items, stats = [], {}
    for company in companies:
        try:
            jobs = fetch(company["token"])
        except Exception as e:  # 네트워크·형식 오류는 기록만 하고 다음 기업으로
            stats[company["token"]] = f"error: {e}"
            continue
        picked = [to_item(company, j, now) for j in jobs if is_target(j)]
        items.extend(picked)
        stats[company["token"]] = f"{len(picked)}/{len(jobs)}"
    return items, stats


JUMPIT_LIST = "https://jumpit-api.saramin.co.kr/api/positions?sort=reg_dt&highlight=false&page={page}"
JUMPIT_VIEW = "https://jumpit.saramin.co.kr/position/{id}"


def fetch_jumpit_page(page):
    req = urllib.request.Request(JUMPIT_LIST.format(page=page),
                                 headers={"User-Agent": "moajob-collector/1.0 (student project)"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return (data.get("result") or {}).get("positions") or []


def kst_end_of(iso):
    """'2027-01-02T23:59:59' (KST, 시간대 없음) -> 유닉스 시각."""
    try:
        dt = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return 0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone(timedelta(hours=9)))
    return int(dt.timestamp())


def jumpit_experience(p):
    lo, hi = p.get("minCareer") or 0, p.get("maxCareer") or 0
    if p.get("newcomer") and lo == 0:
        return "신입" if hi == 0 else f"신입/경력 ~{hi}년"
    if lo and hi and hi < 20:
        return f"경력 {lo}~{hi}년"
    if lo:
        return f"경력 {lo}년 이상"
    return "경력무관"


def jumpit_to_item(p, now):
    skills = []
    for raw in p.get("techStacks") or []:
        name = normalize_skill(raw)
        if name not in skills:
            skills.append(name)
    expires = 0 if p.get("alwaysOpen") else kst_end_of(p.get("closedAt"))
    return {
        "id": f"jumpit#{p['id']}",
        "source": "점핏",
        "url": JUMPIT_VIEW.format(id=p["id"]),
        "title": p.get("title", ""),
        "company": p.get("companyName", ""),
        "location": ", ".join(p.get("locations") or []),
        "jobType": p.get("jobCategory", ""),
        "experience": jumpit_experience(p),
        "education": "",
        "salary": "",
        "keywords": ",".join(skills),
        "skills": skills,
        "postedAt": now,
        "expiresAt": expires,
        "collectedAt": now,
        "ttl": (expires + 7 * DAY) if expires else now + 14 * DAY,
    }


def collect_jumpit(max_pages=30, now=None, fetch=fetch_jumpit_page, pause=1.0):
    now = int(now if now is not None else time.time())
    items, seen, pages = [], set(), 0
    for page in range(1, max_pages + 1):
        try:
            positions = fetch(page)
        except Exception as e:
            return items, f"error on page {page}: {e} ({len(items)} saved)"
        pages += 1
        new = [p for p in positions if p.get("id") not in seen]
        if not new:
            break
        for p in new:
            seen.add(p["id"])
            if p.get("closedAt") and not p.get("alwaysOpen") and kst_end_of(p["closedAt"]) < now:
                continue
            items.append(jumpit_to_item(p, now))
        if pause:
            time.sleep(pause)
    return items, f"{len(items)} from {pages} pages"


def stale_board_ids(existing_ids, items, stats):
    """이번 수집에서 성공한 기업(gh#<token>#)의 기존 공고 중 이번 결과에 없는 id."""
    fresh = {i["id"] for i in items}
    ok = {t for t, v in stats.items() if t != "jumpit" and not str(v).startswith("error")}
    return {
        key for key in existing_ids
        if key.startswith("gh#") and key.split("#")[1] in ok and key not in fresh
    }


def lambda_handler(event, context):
    import boto3

    table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    items, stats = collect()
    if os.environ.get("JUMPIT_ENABLED", "1") == "1":
        jumpit_items, stats["jumpit"] = collect_jumpit(int(os.environ.get("JUMPIT_MAX_PAGES", "30")))
        items.extend(jumpit_items)

    # 이미 저장된 공고는 처음 수집한 시각(postedAt)과 LLM 분석 결과를 지킵니다
    existing = {}
    kwargs = {"ProjectionExpression": "id, postedAt, analyzedAt, #s", "ExpressionAttributeNames": {"#s": "source"}}
    while True:
        page = table.scan(**kwargs)
        for it in page.get("Items", []):
            existing[it["id"]] = it
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    for item in items:
        old = existing.get(item["id"])
        if old and old.get("postedAt") and item["id"].startswith("jumpit#"):
            item["postedAt"] = int(old["postedAt"])

    if os.environ.get("ANALYZE_WITH_LLM") == "1" and os.environ.get("ANTHROPIC_API_KEY"):
        from .analyze import enrich_job

        limit = int(os.environ.get("LLM_LIMIT", "20"))
        done = 0
        for i, item in enumerate(items):
            # 본문이 있는 공고만(점핏은 목록만 읽어 본문이 없음), 이미 분석한 공고는 건너뜀
            if done >= limit or not item.get("description"):
                continue
            if (existing.get(item["id"]) or {}).get("analyzedAt"):
                continue
            try:
                items[i] = enrich_job(item)
                done += 1
            except Exception as e:
                print(f"analyze failed {item['id']}: {e}")

    with table.batch_writer(overwrite_by_pkeys=["id"]) as batch:
        for item in items:
            batch.put_item(Item=item)

    # 샘플 공고는 실제 공고가 들어오면 지웁니다.
    # 기업 채용페이지 공고는 이번에 그 기업을 제대로 읽었는데 없으면(내려갔거나 필터에서 빠짐) 바로 지웁니다.
    removed, stale = 0, stale_board_ids(existing, items, stats)
    if items:
        with table.batch_writer() as batch:
            for key, it in existing.items():
                if it.get("source") == "sample" or key in stale:
                    batch.delete_item(Key={"id": key})
                    removed += 1

    result = {"saved": len(items), "removed": removed, "stats": stats}
    print(json.dumps(result, ensure_ascii=False))
    return result
