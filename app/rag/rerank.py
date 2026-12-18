"""리랭킹. 후보를 넉넉히 뽑아 판단용 모델이 다시 점수를 매기고 상위만 쓴다.

서버에서 크로스 인코더를 돌릴 수 없어 LLM 한 번 호출로 대신한다.
"""

from pydantic import BaseModel, Field

from app.rag.prompts import RERANK_SYSTEM
from app.rag.search import Doc

MAX_CHARS_PER_DOC = 600


class RankItem(BaseModel):
    index: int = Field(description="후보 번호")
    score: float = Field(description="질문과의 관련도, 0에서 1 사이")


class Ranking(BaseModel):
    items: list[RankItem]


async def rerank(question: str, docs: list[Doc], decision_model, top_n: int = 4) -> list[Doc]:
    if len(docs) <= 1:
        return docs[:top_n]
    listing = "\n\n".join(f"[후보 {i}]\n{d.content[:MAX_CHARS_PER_DOC]}" for i, d in enumerate(docs))
    try:
        ranking = await decision_model.with_structured_output(Ranking).ainvoke(
            [("system", RERANK_SYSTEM), ("human", f"질문: {question}\n\n{listing}")]
        )
    except Exception:
        return docs[:top_n]  # 리랭킹이 실패해도 검색은 멈추지 않는다

    scores: dict[int, float] = {}
    for item in ranking.items:
        if 0 <= item.index < len(docs) and item.index not in scores:
            scores[item.index] = item.score
    # 점수를 받은 후보를 점수순으로, 못 받은 후보는 원래 순서로 뒤에 둔다
    ranked = sorted(scores, key=lambda i: -scores[i])
    rest = [i for i in range(len(docs)) if i not in scores]
    return [docs[i] for i in (ranked + rest)[:top_n]]
