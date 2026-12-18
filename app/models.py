"""모델 객체를 만드는 곳.

- answer: 강의자료 답 쓰기, 일차 요약, 퀴즈 만들기 (Solar)
- decision: 분류, 리랭킹, 근거 확인, 단답 채점, 웹 보완 에이전트 (Claude Haiku)

답을 쓰는 모델과 판단하는 모델을 다른 회사 것으로 나눈다.
"""

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from app.config import get_settings


@dataclass
class Models:
    answer: Any
    decision: Any


@lru_cache(maxsize=1)
def get_models() -> Models:
    from langchain_anthropic import ChatAnthropic
    from langchain_upstage import ChatUpstage

    s = get_settings()
    return Models(
        answer=ChatUpstage(model=s.answer_model, api_key=s.upstage_api_key, timeout=60),
        # temperature 같은 샘플링 값은 넘기지 않는다(최신 Claude 모델은 거부한다)
        decision=ChatAnthropic(model=s.decision_model, api_key=s.anthropic_api_key, max_tokens=2048, timeout=45),
    )
