"""Claude API 호출을 한곳에 모았습니다. 이력서 수정(F-04), 포트폴리오 피드백(F-05)이 씁니다.

인증: 환경변수 ANTHROPIC_API_KEY (Lambda에서는 환경변수나 Secrets Manager로 넣기)
모델: 환경변수 MOAJOB_MODEL 로 바꿀 수 있고 기본값은 claude-opus-5-5 입니다.
"""
import json
import os

import anthropic

DEFAULT_MODEL = "claude-opus-5-5"


class LLMError(Exception):
    """모델이 거절했거나 응답이 잘린 경우. API가 사용자에게 보여 줄 메시지를 담습니다."""


_client = None


def get_client():
    global _client
    if _client is None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise LLMError("AI 기능이 아직 켜지지 않았습니다. 관리자가 ANTHROPIC_API_KEY를 설정해야 합니다.")
        _client = anthropic.Anthropic()
    return _client


def ask_json(system, user_content, schema, effort="high", max_tokens=16000, client=None):
    """JSON 스키마를 지키는 답을 받아 dict로 돌려줍니다.

    - output_config.format 으로 응답 형식을 강제합니다.
    - 안전 분류기가 거절하면 서버 측 fallbacks 가 다른 모델로 한 번 더 시도합니다.
    """
    client = client or get_client()
    response = client.beta.messages.create(
        model=os.environ.get("MOAJOB_MODEL", DEFAULT_MODEL),
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user_content}],
        output_config={
            "effort": effort,
            "format": {"type": "json_schema", "schema": schema},
        },
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if response.stop_reason == "refusal":
        raise LLMError("AI가 이 요청을 처리하지 못했습니다. 입력 내용을 확인해 주세요.")
    if response.stop_reason == "max_tokens":
        raise LLMError("AI 응답이 너무 길어 잘렸습니다. 입력을 줄여 다시 시도해 주세요.")
    text = next(b.text for b in response.content if b.type == "text")
    return json.loads(text)
