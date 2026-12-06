#!/usr/bin/env bash
# 모아잡 전체를 AWS에 올립니다. AWS 콘솔의 CloudShell에서 실행하세요.
#
#   curl -sL https://raw.githubusercontent.com/moajob/moajob_AI/main/deploy/deploy.sh | bash
#
# 만드는 것 (이미 있으면 업데이트만 함, 여러 번 실행해도 안전)
#   DynamoDB  moajob-jobs          공고 테이블 (샘플 공고를 넣음)
#   IAM 역할  moajob-lambda-role   Lambda가 DynamoDB·로그에 접근하는 권한
#   Lambda    moajob-api           moajob_AI 코드 (추천, 대시보드, 이력서, 포트폴리오)
#   HTTP API  moajob-api           Lambda 앞단 (API Gateway)
#   S3        moajob-web-<계정ID>   프론트엔드 정적 웹사이트 (moajob_FE 빌드)
#
# 바꿀 수 있는 값 (환경변수)
#   AI_BRANCH  moajob_AI 브랜치 (기본 main)
#   FE_BRANCH  moajob_FE 브랜치 (기본 feature/frontend-setup)
#   SEED       1이면 샘플 공고를 넣음 (기본 0, 실제 공고는 수집기 moajob-collector가 넣음)
set -euo pipefail

REGION="${AWS_REGION:-ap-southeast-2}"
AI_BRANCH="${AI_BRANCH:-main}"
FE_BRANCH="${FE_BRANCH:-feature/frontend-setup}"
SEED="${SEED:-0}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION" AWS_PAGER=""

TABLE=moajob-jobs
ROLE=moajob-lambda-role
FUNC=moajob-api
API_NAME=moajob-api
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="moajob-web-${ACCOUNT}"
WORK="$HOME/moajob-deploy"

step() { printf '\n\033[1;34m== %s\033[0m\n' "$*"; }

step "준비: 계정 $ACCOUNT, 리전 $REGION"
rm -rf "$WORK" && mkdir -p "$WORK" && cd "$WORK"
git clone -q --depth 1 -b "$AI_BRANCH" https://github.com/moajob/moajob_AI ai
git clone -q --depth 1 -b "$FE_BRANCH" https://github.com/moajob/moajob_FE fe

step "1/5 DynamoDB 테이블 $TABLE"
if ! aws dynamodb describe-table --table-name "$TABLE" >/dev/null 2>&1; then
  aws dynamodb create-table --table-name "$TABLE" \
    --attribute-definitions AttributeName=id,AttributeType=S \
    --key-schema AttributeName=id,KeyType=HASH \
    --billing-mode PAY_PER_REQUEST >/dev/null
  aws dynamodb wait table-exists --table-name "$TABLE"
  aws dynamodb update-time-to-live --table-name "$TABLE" \
    --time-to-live-specification "Enabled=true,AttributeName=ttl" >/dev/null
fi
if [ "$SEED" = "1" ]; then
  python3 -m pip install -q --user boto3 >/dev/null 2>&1 || true
  TABLE_NAME="$TABLE" python3 ai/deploy/seed_jobs.py
fi

step "2/5 IAM 역할 $ROLE"
if ! aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document '{
    "Version":"2012-10-17","Statement":[{"Effect":"Allow",
    "Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name "$ROLE" \
    --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
  sleep 10  # 새 역할이 Lambda에서 보이기까지 잠깐 걸립니다
fi
aws iam put-role-policy --role-name "$ROLE" --policy-name moajob-dynamodb --policy-document "{
  \"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",
  \"Action\":[\"dynamodb:Scan\",\"dynamodb:GetItem\",\"dynamodb:Query\",\"dynamodb:PutItem\",\"dynamodb:BatchWriteItem\",\"dynamodb:DeleteItem\"],
  \"Resource\":\"arn:aws:dynamodb:${REGION}:${ACCOUNT}:table/${TABLE}\"}]}"
ROLE_ARN=$(aws iam get-role --role-name "$ROLE" --query Role.Arn --output text)

step "3/5 Lambda $FUNC"
rm -rf build && mkdir build
python3 -m pip install -q --target build --platform manylinux2014_x86_64 \
  --implementation cp --python-version 3.12 --only-binary=:all: anthropic pypdf olefile
cp -r ai/moajob_ai ai/lambda_function.py ai/collector_function.py build/
(cd build && zip -qr ../lambda.zip .)
if aws lambda get-function --function-name "$FUNC" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$FUNC" --zip-file fileb://lambda.zip >/dev/null
  aws lambda wait function-updated --function-name "$FUNC"
  # 이미 설정된 ANTHROPIC_API_KEY는 지우지 않고 TABLE_NAME만 맞춥니다
  ENV_JSON=$(aws lambda get-function-configuration --function-name "$FUNC" \
    --query 'Environment.Variables' --output json | python3 -c "
import json,sys; v=json.load(sys.stdin) or {}; v['TABLE_NAME']='$TABLE'; print(json.dumps({'Variables':v}))")
  aws lambda update-function-configuration --function-name "$FUNC" \
    --timeout 90 --memory-size 512 --environment "$ENV_JSON" >/dev/null
else
  for i in 1 2 3 4 5; do
    aws lambda create-function --function-name "$FUNC" --runtime python3.12 \
      --handler lambda_function.lambda_handler --role "$ROLE_ARN" \
      --zip-file fileb://lambda.zip --timeout 90 --memory-size 512 \
      --environment "Variables={TABLE_NAME=$TABLE}" >/dev/null && break
    echo "역할 준비를 기다리는 중... ($i)"; sleep 10
  done
fi
aws lambda wait function-updated --function-name "$FUNC"
FUNC_ARN=$(aws lambda get-function --function-name "$FUNC" --query Configuration.FunctionArn --output text)

step "3b/5 수집기 Lambda moajob-collector (매일 03:00 KST)"
COLLECTOR=moajob-collector
if aws lambda get-function --function-name "$COLLECTOR" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$COLLECTOR" --zip-file fileb://lambda.zip >/dev/null
  aws lambda wait function-updated --function-name "$COLLECTOR"
  CENV=$(aws lambda get-function-configuration --function-name "$COLLECTOR" \
    --query 'Environment.Variables' --output json | python3 -c "
import json,sys; v=json.load(sys.stdin) or {}; v['TABLE_NAME']='$TABLE'; v.setdefault('ANALYZE_WITH_LLM','1'); print(json.dumps({'Variables':v}))")
  aws lambda update-function-configuration --function-name "$COLLECTOR" \
    --timeout 300 --memory-size 512 --environment "$CENV" >/dev/null
else
  aws lambda create-function --function-name "$COLLECTOR" --runtime python3.12 \
    --handler collector_function.lambda_handler --role "$ROLE_ARN" \
    --zip-file fileb://lambda.zip --timeout 300 --memory-size 512 \
    --environment "Variables={TABLE_NAME=$TABLE,ANALYZE_WITH_LLM=1}" >/dev/null
fi
aws lambda wait function-updated --function-name "$COLLECTOR"
COLLECTOR_ARN=$(aws lambda get-function --function-name "$COLLECTOR" --query Configuration.FunctionArn --output text)
RULE_ARN=$(aws events put-rule --name moajob-collect-daily \
  --schedule-expression "cron(0 18 * * ? *)" --query RuleArn --output text)
aws events put-targets --rule moajob-collect-daily --targets "Id=collector,Arn=$COLLECTOR_ARN" >/dev/null
aws lambda add-permission --function-name "$COLLECTOR" --statement-id events-daily \
  --action lambda:InvokeFunction --principal events.amazonaws.com --source-arn "$RULE_ARN" >/dev/null 2>&1 || true
echo "지금 한 번 수집합니다..."
aws lambda invoke --function-name "$COLLECTOR" --cli-read-timeout 310 collect.json >/dev/null
cat collect.json; echo

step "4/5 API Gateway $API_NAME"
API_ID=$(aws apigatewayv2 get-apis --query "Items[?Name=='$API_NAME'].ApiId | [0]" --output text)
if [ "$API_ID" = "None" ] || [ -z "$API_ID" ]; then
  API_ID=$(aws apigatewayv2 create-api --name "$API_NAME" --protocol-type HTTP --target "$FUNC_ARN" \
    --cors-configuration 'AllowOrigins=*,AllowMethods=GET,POST,OPTIONS,AllowHeaders=*' \
    --query ApiId --output text)
  aws lambda add-permission --function-name "$FUNC" --statement-id apigw-invoke \
    --action lambda:InvokeFunction --principal apigateway.amazonaws.com \
    --source-arn "arn:aws:execute-api:${REGION}:${ACCOUNT}:${API_ID}/*" >/dev/null
fi
API_URL=$(aws apigatewayv2 get-api --api-id "$API_ID" --query ApiEndpoint --output text)

step "5/5 프론트엔드 빌드 후 S3 $BUCKET"
NODE_MAJOR=$(node -v 2>/dev/null | sed 's/v\([0-9]*\).*/\1/' || echo 0)
if [ "${NODE_MAJOR:-0}" -lt 22 ]; then
  echo "Node 22를 임시로 받습니다 (현재 $(node -v 2>/dev/null || echo 없음))"
  curl -sL https://nodejs.org/dist/v22.12.0/node-v22.12.0-linux-x64.tar.xz | tar -xJ -C "$WORK"
  export PATH="$WORK/node-v22.12.0-linux-x64/bin:$PATH"
fi
(cd fe && npm ci --no-audit --no-fund --loglevel=error \
  && VITE_API_URL="$API_URL" VITE_USE_MOCK=false npm run build)
rm -rf fe/node_modules  # CloudShell 디스크(1GB) 아끼기

if ! aws s3api head-bucket --bucket "$BUCKET" >/dev/null 2>&1; then
  aws s3api create-bucket --bucket "$BUCKET" \
    --create-bucket-configuration LocationConstraint="$REGION" >/dev/null
fi
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=false,RestrictPublicBuckets=false
aws s3api put-bucket-policy --bucket "$BUCKET" --policy "{
  \"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Principal\":\"*\",
  \"Action\":\"s3:GetObject\",\"Resource\":\"arn:aws:s3:::${BUCKET}/*\"}]}"
aws s3 website "s3://$BUCKET" --index-document index.html --error-document index.html
aws s3 sync fe/dist "s3://$BUCKET" --delete --only-show-errors
S3_SITE="${BUCKET}.s3-website-${REGION}.amazonaws.com"

# HTTPS 주소용 CloudFront (브라우저가 http를 막는 경우가 많아서). 처음 만들 때 5분쯤 걸립니다.
CF_ID=$(aws cloudfront list-distributions \
  --query "DistributionList.Items[?Comment=='moajob-web'].Id | [0]" --output text)
if [ "$CF_ID" = "None" ] || [ -z "$CF_ID" ]; then
  cat > cf.json <<JSON
{
  "CallerReference": "moajob-web-$(date +%s)",
  "Comment": "moajob-web",
  "Enabled": true,
  "DefaultRootObject": "index.html",
  "Origins": {"Quantity": 1, "Items": [{
    "Id": "s3-website", "DomainName": "${S3_SITE}",
    "CustomOriginConfig": {"HTTPPort": 80, "HTTPSPort": 443, "OriginProtocolPolicy": "http-only"}
  }]},
  "DefaultCacheBehavior": {
    "TargetOriginId": "s3-website",
    "ViewerProtocolPolicy": "redirect-to-https",
    "CachePolicyId": "658327ea-f89d-4fab-a63d-7e88639e58f6",
    "AllowedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]},
    "Compress": true
  },
  "CustomErrorResponses": {"Quantity": 1, "Items": [
    {"ErrorCode": 404, "ResponsePagePath": "/index.html", "ResponseCode": "200", "ErrorCachingMinTTL": 0}
  ]},
  "PriceClass": "PriceClass_200"
}
JSON
  CF_ID=$(aws cloudfront create-distribution --distribution-config file://cf.json \
    --query Distribution.Id --output text)
  echo "CloudFront 배포를 만드는 중입니다. 몇 분 뒤부터 HTTPS 주소가 열립니다."
else
  aws cloudfront create-invalidation --distribution-id "$CF_ID" --paths '/*' >/dev/null
fi
CF_DOMAIN=$(aws cloudfront get-distribution --id "$CF_ID" --query Distribution.DomainName --output text)
SITE_URL="https://${CF_DOMAIN}"

step "확인"
curl -s "$API_URL/dashboard" | head -c 300; echo
printf '\n\033[1;32m완료\033[0m\n  웹사이트: %s\n  (S3 원본: http://%s)\n  API:      %s\n' "$SITE_URL" "$S3_SITE" "$API_URL"
echo "  이력서·포트폴리오 AI는 Lambda $FUNC 환경변수에 ANTHROPIC_API_KEY를 넣어야 켜집니다."
