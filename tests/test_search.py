from app.rag.search import rrf


def test_rrf_example_from_spec():
    # 의미 검색 A,B,C,D,E / 키워드 검색 D,C → D, C 가 위로, A 가 3위
    order = [i for i, _ in rrf([[1, 2, 3, 4, 5], [4, 3]])]
    assert order[:3] == [4, 3, 1]


def test_rrf_scores():
    scores = dict(rrf([[7], [7]]))
    assert abs(scores[7] - 2 / 61) < 1e-9


def test_rrf_empty():
    assert rrf([[], []]) == []


async def test_retrieve_does_not_hold_a_connection_during_model_calls(monkeypatch):
    """임베딩과 리랭킹은 몇 초씩 걸린다. 그동안 DB 연결을 쥐고 있으면 동시 사용자 몇 명에 풀이 바닥난다."""
    from contextlib import asynccontextmanager

    from app.config import Settings
    from app.rag import embed, rerank, search

    held = {"n": 0}
    during = []

    class Pool:
        @asynccontextmanager
        async def connection(self):
            held["n"] += 1
            try:
                yield object()
            finally:
                held["n"] -= 1

    d = search.Doc(chunk_id=1, day=1, title="예시", page=1, section="가", section_seq=1, document_id=1,
                   content="지어낸 내용", score=0.9)

    async def fake_embed(q):
        during.append(("embed", held["n"]))
        return [0.0]

    async def fake_rerank(question, docs, model, top_n=4):
        during.append(("rerank", held["n"]))
        return docs[:top_n]

    async def fake_vector(conn, qvec, limit, day=None):
        return [d]

    async def fake_keyword(conn, question, limit=20, day=None):
        return [d]

    monkeypatch.setattr(embed, "aembed_query", fake_embed)
    monkeypatch.setattr(rerank, "rerank", fake_rerank)
    monkeypatch.setattr(search, "vector_search", fake_vector)
    monkeypatch.setattr(search, "keyword_search", fake_keyword)
    s = Settings(_env_file=None, database_url="postgresql://u:p@h/d", upstage_api_key="x", anthropic_api_key="x",
                 jwt_secret="s" * 32, answer_model="m", embed_passage_model="p", embed_query_model="q")

    class M:
        decision = None

    out = await search.retrieve(Pool(), "물음", None, M(), s)
    assert [x.chunk_id for x in out.cited] == [1]
    assert during == [("embed", 0), ("rerank", 0)] and held["n"] == 0
