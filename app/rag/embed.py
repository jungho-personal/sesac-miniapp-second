"""임베딩. 문서와 질문은 같은 모델의 문서용, 질문용으로 바꾼다."""

from functools import lru_cache

from langchain_upstage import UpstageEmbeddings

from app.config import get_settings

BATCH = 50


@lru_cache(maxsize=1)
def _client() -> UpstageEmbeddings:
    s = get_settings()
    # 라이브러리가 모델 이름 뒤에 -passage, -query 를 붙여 부른다
    return UpstageEmbeddings(model=s.embed_passage_model, api_key=s.upstage_api_key)


def embed_passages(texts: list[str]) -> list[list[float]]:
    out: list[list[float]] = []
    for i in range(0, len(texts), BATCH):
        out.extend(_client().embed_documents(texts[i : i + BATCH]))
    return out


def embed_query(text: str) -> list[float]:
    return _client().embed_query(text)


async def aembed_query(text: str) -> list[float]:
    return await _client().aembed_query(text)
