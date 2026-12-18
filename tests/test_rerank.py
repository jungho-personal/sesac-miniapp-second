from app.rag.rerank import rerank
from app.rag.search import Doc
from tests.fakes import FakeModel


def docs(n):
    return [Doc(chunk_id=i, day=1, title="t", page=i, section="s", section_seq=1, document_id=1,
                content=f"내용 {i}", score=0.0) for i in range(n)]


RANK = {"items": [{"index": 2, "score": 0.9}, {"index": 0, "score": 0.5}, {"index": 1, "score": 0.1}]}


async def test_rerank_orders_by_score_and_cuts():
    d = docs(3)
    out = await rerank("질문", d, FakeModel(structured={"Ranking": [RANK]}), top_n=2)
    assert [x.chunk_id for x in out] == [2, 0]


async def test_rerank_failure_keeps_input_order():
    d = docs(3)
    out = await rerank("질문", d, FakeModel(structured={"Ranking": [RuntimeError("boom")]}), top_n=2)
    assert [x.chunk_id for x in out] == [0, 1]


async def test_rerank_ignores_unknown_index():
    d = docs(2)
    bad = {"items": [{"index": 9, "score": 1.0}, {"index": 1, "score": 0.8}]}
    out = await rerank("질문", d, FakeModel(structured={"Ranking": [bad]}), top_n=2)
    assert [x.chunk_id for x in out] == [1, 0]  # 점수를 못 받은 후보는 뒤에 원래 순서로
