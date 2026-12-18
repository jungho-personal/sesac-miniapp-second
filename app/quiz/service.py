"""퀴즈 만들기와 채점. 모델은 밖에서 주입받는다."""

import logging
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

log = logging.getLogger("app.quiz")

MAX_CHARS_PER_CHUNK = 1200

GENERATE_SYSTEM = (
    "너는 강의 복습용 퀴즈를 만드는 도우미다. 아래 [근거 N] 에 있는 내용만 사용해 문제를 만든다. "
    "4지선다(kind=choice)와 단답(kind=short)을 섞어서 만든다. "
    "choice 는 보기를 정확히 4개 주고 answer 는 보기 중 하나와 글자까지 똑같아야 한다. "
    "short 는 choices 를 빈 목록으로 두고 짧은 정답을 answer 에 쓴다. "
    "각 문제의 source_chunk_id 에는 그 문제의 근거 번호(chunk_id)를 그대로 적는다. "
    "explanation 에는 정답인 이유를 한두 문장으로 쓴다. 근거에 없는 내용은 묻지 않는다."
)
GRADE_SYSTEM = (
    "정답과 학생의 답을 비교해 뜻이 같으면 correct 를 true 로 한다. 표현이나 띄어쓰기가 달라도 뜻이 같으면 맞다. "
    "뜻이 다르거나 일부만 맞으면 false 이다."
)


class QuizItem(BaseModel):
    kind: Literal["choice", "short"]
    question: str
    choices: list[str] = Field(default_factory=list)
    answer: str
    explanation: str
    source_chunk_id: int

    @model_validator(mode="after")
    def _check_shape(self):
        if not self.question.strip() or not self.answer.strip():
            raise ValueError("빈 문제나 정답")
        if self.kind == "choice":
            if len(self.choices) != 4 or self.answer not in self.choices:
                raise ValueError("4지선다 모양이 아님")
        elif self.choices:
            raise ValueError("단답은 보기가 없어야 함")
        return self


class QuizDraft(BaseModel):
    """모델이 돌려주는 초안. 모양 검사는 문항마다 따로 해서 틀린 것만 버린다."""

    items: list[dict]


class Verdict(BaseModel):
    correct: bool = Field(description="학생의 답이 정답과 뜻이 같으면 true")


async def generate_quiz(chunks: list[dict], models, n: int = 3) -> list[QuizItem]:
    if not chunks:
        return []
    allowed = {c["chunk_id"] for c in chunks}
    listing = "\n\n".join(
        f"[근거 {c['chunk_id']}] ({c.get('day')}일차 {c.get('page')}쪽)\n{c['content'][:MAX_CHARS_PER_CHUNK]}"
        for c in chunks
    )
    human = f"{n}개의 문제를 만들어 줘.\n\n{listing}"
    draft = await models.answer.with_structured_output(QuizDraft).ainvoke([("system", GENERATE_SYSTEM), ("human", human)])
    items: list[QuizItem] = []
    for raw in draft.items:
        try:
            it = QuizItem.model_validate(raw)
        except ValidationError:
            continue
        if it.source_chunk_id in allowed:
            items.append(it)
    return items[:n]


async def grade(item: QuizItem, user_answer: str, models) -> bool:
    given = (user_answer or "").strip()
    if not given:
        return False
    if item.kind == "choice":
        return given == item.answer.strip()
    try:
        verdict = await models.decision.with_structured_output(Verdict).ainvoke(
            [("system", GRADE_SYSTEM), ("human", f"문제: {item.question}\n정답: {item.answer}\n학생의 답: {given}")]
        )
    except Exception as e:  # 채점 모델이 실패하면 틀린 것으로 처리한다
        log.error("단답 채점 실패: %s", type(e).__name__)
        return False
    return bool(verdict.correct)
