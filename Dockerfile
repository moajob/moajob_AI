# 모아잡 AI 서버 (FastAPI). 백엔드 EC2에서:
#   docker build -t moajob-ai .
#   docker run -d --name moajob-ai --restart unless-stopped -p 127.0.0.1:8000:8000 \
#     -e TABLE_NAME=moajob-jobs -e AWS_REGION=ap-southeast-2 -e ANTHROPIC_API_KEY=... moajob-ai
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt requirements-server.txt ./
RUN pip install --no-cache-dir -r requirements-server.txt

COPY moajob_ai ./moajob_ai

# root가 아닌 계정으로 실행
RUN useradd --create-home appuser
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"

# LLM 요청이 오래 걸려도 다른 요청을 받을 수 있게 worker 2개
CMD ["uvicorn", "moajob_ai.server:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
