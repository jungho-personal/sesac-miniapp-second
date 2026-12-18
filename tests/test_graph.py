import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.config import Settings
from app.graph.build import build_graph, stream_answer
from app.graph.nodes import NO_EVIDENCE
from app.models import Models
from app.rag.search import Doc, Retrieved
from tests.fakes import FakeModel, FakePool

SETTINGS = Settings(_env_file=None, database_url="postgresql://u:p@h/d", upstage_api_key="x",
                    anthropic_api_key="x", jwt_secret="s" * 32, answer_model="m",
                    embed_passage_model="p", embed_query_model="q")


def doc(i, page=None):
    return Doc(chunk_id=i, day=9, title="예시 강의", page=page or i, section="가 › 나", section_seq=1,
               document_id=1, content=f"지어낸 근거 내용 {i}", score=0.5)


def make(classify, grounds=({"grounded": True, "reason": "ok"},), texts=("답입니다 [근거 1]. 또 [근거 2].",),
         similarity=0.8, cited=(1, 2), day_docs=(), web_fn=None):
    calls = {"retrieve": 0}
    decision = FakeModel(structured={"Classification": [classify] if not isinstance(classify, list) else classify,
                                     "GroundCheck": list(grounds)}, texts=["안녕하세요. 복습 질문을 해 보세요."])
    answer = FakeModel(texts=list(texts))

    async def retrieve_fn(conn, question, day, models, settings):
        calls["retrieve"] += 1
        picked = [doc(i) for i in cited]
        return Retrieved(docs=picked, cited=picked, top_similarity=similarity)

    async def fetch_day_fn(conn, day):
        return list(day_docs)

    graph = build_graph(Models(answer=answer, decision=decision), SETTINGS, FakePool(), InMemorySaver(),
                        retrieve_fn=retrieve_fn, fetch_day_fn=fetch_day_fn, web_fn=web_fn)
    return graph, decision, answer, calls


async def run(graph, text, thread="t1"):
    return await graph.ainvoke({"messages": [HumanMessage(text)]}, {"configurable": {"thread_id": thread}})


QA = {"route": "lecture_qa", "day": None, "query": "다시 쓴 질문"}


async def test_other_route_skips_search():
    graph, _, answer, calls = make({"route": "other", "day": None, "query": "안녕"})
    out = await run(graph, "안녕")
    assert calls["retrieve"] == 0 and out["route"] == "other" and out["answer"] and answer.count("text") == 0


async def test_lecture_qa_answers_with_citations():
    graph, _, _, _ = make(QA)
    out = await run(graph, "지표 알려 줘")
    assert out["answer"].startswith("답입니다")
    assert [c["n"] for c in out["cited"]] == [1, 2]
    assert all({"n", "chunk_id", "day", "title", "page", "excerpt"} <= set(c) for c in out["cited"])


async def test_low_similarity_goes_to_web_placeholder():
    graph, _, answer, _ = make(QA, similarity=0.1)
    out = await run(graph, "강의에 없는 것")
    assert out["route"] == "web" and out["answer"] == NO_EVIDENCE and answer.count("text") == 0


async def test_ground_check_retries_once_then_fixed_sentence():
    bad = {"grounded": False, "reason": "근거에 없음"}
    graph, _, answer, _ = make(QA, grounds=[bad, bad])
    out = await run(graph, "질문")
    assert answer.count("text") == 2 and out["answer"] == NO_EVIDENCE and out["cited"] == []


async def test_ground_check_pass_keeps_answer():
    graph, _, answer, _ = make(QA)
    out = await run(graph, "질문")
    assert answer.count("text") == 1 and out["answer"].startswith("답입니다")


async def test_day_summary_for_missing_day():
    graph, _, answer, _ = make({"route": "day_summary", "day": 30, "query": "30일차 내용"})
    out = await run(graph, "30일차에 뭐 배웠지?")
    assert answer.count("text") == 0 and out["answer"] == "30일차 강의자료가 없습니다."


async def test_day_summary_uses_all_day_chunks():
    graph, _, answer, calls = make({"route": "day_summary", "day": 9, "query": "9일차 내용"},
                                   texts=["9일차 요약 [근거 1] [근거 3]"], day_docs=[doc(1), doc(2), doc(3)])
    out = await run(graph, "9일차에 뭐 배웠지?")
    assert calls["retrieve"] == 0 and answer.count("text") == 1
    assert [c["chunk_id"] for c in out["cited"]] == [1, 3]


async def test_followup_uses_checkpoint():
    graph, decision, _, _ = make(QA)
    await run(graph, "첫 질문입니다")
    await run(graph, "그거 다시 설명해 줘")
    second = [m for n, m in decision.calls if n == "Classification"][1]
    assert "첫 질문입니다" in str(second)


async def test_classifier_failure_falls_back_to_lecture_qa():
    graph, _, _, calls = make(RuntimeError("boom"))
    out = await run(graph, "원래 질문")
    assert out["route"] == "lecture_qa" and out["query"] == "원래 질문" and calls["retrieve"] == 1


async def test_citation_outside_range_is_dropped():
    graph, _, _, _ = make(QA, texts=["답 [근거 1] 그리고 [근거 9]"])
    out = await run(graph, "질문")
    assert [c["n"] for c in out["cited"]] == [1]


async def test_stream_answer_event_order():
    graph, _, _, _ = make(QA)
    events = [e async for e in stream_answer(graph, "t9", "질문")]
    kinds = [e["type"] for e in events]
    assert kinds[0] == "route" and kinds[-1] == "final" and "token" in kinds
    assert "".join(e["text"] for e in events if e["type"] == "token").startswith("답입니다")
    assert events[-1]["cited"] and events[-1]["route"] == "lecture_qa"


# ---------- 웹 보완 ----------

from app.graph.web_agent import WEB_NOTICE, WebAnswer  # noqa: E402

SOURCES = [{"title": "지어낸 문서", "url": "https://example.com/a"}]


def web_ok(calls=None):
    async def web_fn(question):
        if calls is not None:
            calls.append(question)
        return WebAnswer(text="웹에서 찾은 답입니다.", sources=SOURCES)
    return web_fn


async def test_low_similarity_goes_to_web():
    asked = []
    graph, _, answer, _ = make(QA, similarity=0.1, web_fn=web_ok(asked))
    out = await run(graph, "강의에 없는 것")
    assert out["route"] == "web" and asked == ["다시 쓴 질문"] and answer.count("text") == 0
    assert out["answer"] == WEB_NOTICE + "\n\n웹에서 찾은 답입니다."
    assert out["web_sources"] == SOURCES and out["cited"] == []


async def test_web_node_without_sources_gives_fixed_sentence():
    async def web_fn(question):
        return WebAnswer(text="출처 없는 답", sources=[])

    graph, _, _, _ = make(QA, similarity=0.1, web_fn=web_fn)
    out = await run(graph, "강의에 없는 것")
    assert out["answer"] == NO_EVIDENCE and out["web_sources"] == []


async def test_web_node_failure_gives_fixed_sentence():
    async def web_fn(question):
        raise RuntimeError("검색 실패")

    graph, _, _, _ = make(QA, similarity=0.1, web_fn=web_fn)
    out = await run(graph, "강의에 없는 것")
    assert out["answer"] == NO_EVIDENCE and out["route"] == "web"


async def test_no_evidence_answer_falls_back_to_web():
    """검색 점수는 넘었지만 답 모델이 근거가 없다고 하면 웹으로 넘어간다."""
    graph, _, _, _ = make(QA, texts=(NO_EVIDENCE,), web_fn=web_ok())
    out = await run(graph, "비슷해 보이지만 강의에 없는 것")
    assert out["route"] == "web" and out["answer"].startswith(WEB_NOTICE)
    assert out["web_sources"] == SOURCES and out["cited"] == []


async def test_day_summary_never_goes_to_web():
    asked = []
    graph, _, _, _ = make({"route": "day_summary", "day": 99, "query": "99일차"}, web_fn=web_ok(asked))
    out = await run(graph, "99일차 뭐 배웠지")
    assert asked == [] and "99일차 강의자료가 없습니다." in out["answer"]


async def test_stream_web_answer_events():
    graph, _, _, _ = make(QA, texts=(NO_EVIDENCE,), web_fn=web_ok())
    events = [e async for e in stream_answer(graph, "t-web", "강의에 없는 것")]
    final = events[-1]
    assert final["type"] == "final" and final["route"] == "web" and final["web"] == SOURCES
    shown = ""
    for e in events:
        if e["type"] == "reset":
            shown = ""
        elif e["type"] == "token":
            shown += e["text"]
    assert shown == final["answer"]  # 화면에 남는 글이 최종 답과 같다
