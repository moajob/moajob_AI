"""F-02 공고 수집: 기업들이 공개한 채용 API(Greenhouse Job Board API)에서 국내 개발 공고를 가져옵니다.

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
from datetime import datetime

from .skills import extract_skills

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
    r"infra|security|보안|qa|research scientist|architect",
    re.I,
)
KOREA = re.compile(r"korea|seoul|서울|한국|pangyo|판교|seongnam|성남|busan|부산|대한민국|south korea", re.I)
NOT_DEV = re.compile(r"sales|marketing|recruit|account manager|영업|마케팅|채용 담당|legal|finance", re.I)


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
    return bool(DEV_TITLE.search(title)) and not NOT_DEV.search(title) and bool(KOREA.search(loc))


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


def lambda_handler(event, context):
    import boto3
    from boto3.dynamodb.conditions import Attr

    table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    items, stats = collect()

    if os.environ.get("ANALYZE_WITH_LLM") == "1" and os.environ.get("ANTHROPIC_API_KEY"):
        from .analyze import enrich_job

        limit = int(os.environ.get("LLM_LIMIT", "20"))
        known = set()
        for item in items[: limit * 5]:
            got = table.get_item(Key={"id": item["id"]}, ProjectionExpression="id, analyzedAt").get("Item")
            if got and got.get("analyzedAt"):
                known.add(item["id"])
        done = 0
        for i, item in enumerate(items):
            if item["id"] in known or done >= limit:
                continue
            try:
                items[i] = enrich_job(item)
                done += 1
            except Exception as e:
                print(f"analyze failed {item['id']}: {e}")

    with table.batch_writer(overwrite_by_pkeys=["id"]) as batch:
        for item in items:
            batch.put_item(Item=item)

    # 샘플 공고는 실제 공고가 들어오면 지웁니다
    removed = 0
    if items:
        scan = table.scan(FilterExpression=Attr("source").eq("sample"), ProjectionExpression="id")
        with table.batch_writer() as batch:
            for it in scan.get("Items", []):
                batch.delete_item(Key={"id": it["id"]})
                removed += 1

    result = {"saved": len(items), "removedSamples": removed, "stats": stats}
    print(json.dumps(result, ensure_ascii=False))
    return result
