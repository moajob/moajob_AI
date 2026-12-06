"""공고 DynamoDB 테이블 읽기. Lambda(lambda_function.py)와 FastAPI 서버(server.py)가 같이 씁니다.

환경변수
  TABLE_NAME : 공고 테이블 이름 (deploy.sh 기본값 moajob-jobs)
  AWS_REGION : 테이블이 있는 리전 (deploy.sh 기본값 ap-southeast-2). EC2에서는 꼭 넣어 주세요.
"""
import os
from decimal import Decimal


def _plain(value):
    if isinstance(value, Decimal):
        return int(value)
    return value


def _table():
    import boto3  # 추천·조회 경로에서만 필요

    return boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


def load_jobs():
    table = _table()
    items, kwargs = [], {}
    while True:
        page = table.scan(**kwargs)
        items.extend(page.get("Items", []))
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return [{k: _plain(v) for k, v in it.items() if k != "ttl"} for it in items]


def load_job(job_id):
    item = _table().get_item(Key={"id": job_id}).get("Item")
    if not item:
        return None
    return {k: _plain(v) for k, v in item.items() if k != "ttl"}
