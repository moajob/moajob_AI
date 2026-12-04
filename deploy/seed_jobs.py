"""샘플 공고를 DynamoDB에 넣습니다. 크롤러가 생기기 전까지 사이트가 비어 보이지 않게 하는 용도입니다.

날짜를 오늘 기준으로 옮겨서, 언제 실행해도 마감 임박·최신 공고가 자연스럽게 보이게 합니다.
사용: TABLE_NAME=moajob-jobs python3 deploy/seed_jobs.py
"""
import json
import os
import sys
import time

import boto3

DAY = 24 * 60 * 60
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "samples", "sample_jobs.json")
jobs = json.load(open(path, encoding="utf-8"))

now = int(time.time())
shift = now - max(j["postedAt"] for j in jobs) - DAY // 2  # 가장 최근 공고가 반나절 전에 올라온 것으로

table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
with table.batch_writer(overwrite_by_pkeys=["id"]) as batch:
    for job in jobs:
        item = dict(job)
        item["postedAt"] = job["postedAt"] + shift
        item["expiresAt"] = job["expiresAt"] + shift
        item["ttl"] = item["expiresAt"] + 30 * DAY  # TTL 삭제는 마감 한 달 뒤로 여유 있게
        batch.put_item(Item=item)
print(f"seeded {len(jobs)} jobs into {os.environ['TABLE_NAME']}", file=sys.stderr)
