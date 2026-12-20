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
    bad = {"reason": "근거에 없음", "unsupported": "지어낸 문장", "grounded": False}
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

from app.graph.web_agent import MIXED_NOTICE, WEB_NOTICE, WebAnswer  # noqa: E402

SOURCES = [{"title": "지어낸 문서", "url": "https://example.com/a"}]


def web_ok(calls=None):
    async def web_fn(question, documents):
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
    async def web_fn(question, documents):
        return WebAnswer(text="출처 없는 답", sources=[])

    graph, _, _, _ = make(QA, similarity=0.1, web_fn=web_fn)
    out = await run(graph, "강의에 없는 것")
    assert out["answer"] == NO_EVIDENCE and out["web_sources"] == []


async def test_web_node_failure_gives_fixed_sentence():
    async def web_fn(question, documents):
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


# ---------- 근거 검증의 일관성, 강의+웹 혼합 답 ----------

BAD = {"reason": "근거에 없는 숫자", "unsupported": "지어낸 문장", "grounded": False}


async def test_ground_check_fail_without_named_sentence_is_ignored():
    """탈락시키면서 근거에 없는 문장을 짚지 못하면 탈락으로 치지 않는다(판정과 이유가 어긋난 경우)."""
    graph, _, answer, _ = make(QA, grounds=({"reason": "문제없음", "unsupported": "", "grounded": False},))
    out = await run(graph, "질문")
    assert out["answer"].startswith("답입니다") and answer.count("text") == 1


def lecture_web(asked=None, text="강의 내용입니다 [근거 1]. 웹 내용입니다.", sources=SOURCES):
    async def web_fn(question, documents):
        if asked is not None:
            asked.append((question, [d["n"] for d in documents]))
        return WebAnswer(text=text, sources=list(sources), lecture_docs=list(documents))
    return web_fn


async def test_partial_answer_is_supplemented_from_web_with_both_sources():
    """강의로 일부만 답했으면 보완 단계로 넘겨, 강의 근거와 웹 출처를 함께 붙인다."""
    asked = []
    graph, _, _, _ = make(QA, texts=("앞부분만 답합니다 [근거 1]. 나머지는 강의자료에서 찾을 수 없습니다.",),
                          grounds=({"reason": "ok", "grounded": True, "missing": True},), web_fn=lecture_web(asked))
    out = await run(graph, "강의 내용과 강의 밖 내용을 함께 묻는 질문")
    assert asked == [("다시 쓴 질문", [1, 2])]  # 이미 찾은 강의 근거를 넘겨준다
    assert out["route"] == "web" and out["answer"] == MIXED_NOTICE + "\n\n강의 내용입니다 [근거 1]. 웹 내용입니다."
    assert [c["n"] for c in out["cited"]] == [1] and out["web_sources"] == SOURCES


async def test_supplement_answer_from_lecture_only_is_kept_as_lecture_answer():
    """보완 단계가 강의자료만으로 답했으면 버리지 않고 강의 답으로 보여 준다."""
    ok = {"reason": "ok", "unsupported": "", "grounded": True}
    graph, decision, _, _ = make(QA, grounds=(BAD, BAD, ok),
                                 web_fn=lecture_web(text="강의로 답합니다 [근거 2].", sources=[]))
    out = await run(graph, "검증에서 두 번 떨어진 질문")
    assert out["route"] == "lecture_qa" and out["answer"] == "강의로 답합니다 [근거 2]."
    assert [c["n"] for c in out["cited"]] == [2] and out["web_sources"] == []
    assert decision.count("GroundCheck") == 3  # 강의 답으로 보여 주기 전에 근거 검증을 거친다


async def test_supplement_answer_from_lecture_only_is_dropped_when_not_grounded():
    """웹 출처 없이 강의 답으로 보여 줄 글이 근거 검증에서 떨어지면 쓰지 않는다."""
    graph, _, _, _ = make(QA, grounds=(BAD, BAD, BAD),
                          web_fn=lecture_web(text="지어낸 문장입니다 [근거 2].", sources=[]))
    out = await run(graph, "검증에서 두 번 떨어진 질문")
    assert out["answer"] == NO_EVIDENCE and out["cited"] == []


async def test_supplement_without_any_source_is_dropped():
    graph, _, _, _ = make(QA, grounds=(BAD, BAD), web_fn=lecture_web(text="출처 표시가 없는 답", sources=[]))
    out = await run(graph, "질문")
    assert out["answer"] == NO_EVIDENCE


async def test_partial_answer_is_kept_when_supplement_fails():
    """보완에 실패해도 이미 근거로 쓴 부분 답은 지우지 않는다."""
    async def web_fn(question, documents):
        raise RuntimeError("검색 실패")

    partial = "앞부분만 답합니다 [근거 1]. 나머지는 강의자료에서 찾을 수 없습니다."
    graph, _, _, _ = make(QA, texts=(partial,), grounds=({"reason": "ok", "grounded": True, "missing": True},),
                          web_fn=web_fn)
    out = await run(graph, "질문")
    assert out["answer"] == partial and out["route"] == "lecture_qa" and [c["n"] for c in out["cited"]] == [1]


async def test_stream_tells_screen_when_supplement_starts():
    """보완 단계는 오래 걸린다. 시작할 때 화면에 알려 진행 표시를 띄울 수 있게 한다."""
    partial = "앞부분만 답합니다 [근거 1]. 나머지는 강의자료에서 찾을 수 없습니다."
    graph, _, _, _ = make(QA, texts=(partial,), grounds=({"reason": "ok", "grounded": True, "missing": True},),
                          web_fn=lecture_web())
    kinds = [(e["type"], e.get("stage")) for e in [e async for e in stream_answer(graph, "t-stage", "질문")]]
    assert ("stage", "web") in kinds and kinds.index(("stage", "web")) < kinds.index(("final", None))


async def test_stream_resends_answer_after_supplement_stage():
    """보완 단계를 알린 뒤에는 답을 다시 보내, 화면이 진행 표시를 지우고 최종 답을 그리게 한다(보완에 실패해 답이 그대로여도)."""
    async def web_fn(question, documents):
        raise RuntimeError("검색 실패")

    partial = "앞부분만 답합니다 [근거 1]. 나머지는 강의자료에서 찾을 수 없습니다."
    graph, _, _, _ = make(QA, texts=(partial,), grounds=({"reason": "ok", "grounded": True, "missing": True},),
                          web_fn=web_fn)
    events = [e async for e in stream_answer(graph, "t-stage3", "질문")]
    kinds = [e["type"] for e in events]
    after = [e for e in events[kinds.index("stage") + 1:] if e["type"] in ("reset", "token")]
    assert [e["type"] for e in after] == ["reset", "token"] and after[1]["text"] == partial


async def test_stream_hides_refusal_sentence_before_supplement():
    """답 모델이 근거 없음이라고 하면, 그 문장을 지우고 보완 단계 진행 표시로 바꾼다."""
    graph, _, _, _ = make(QA, texts=(NO_EVIDENCE,), web_fn=web_ok())
    kinds = [(e["type"], e.get("stage")) for e in [e async for e in stream_answer(graph, "t-stage2", "질문")]]
    assert ("stage", "web") in kinds and "stage" not in [k for k, _ in kinds[:1]]


def test_excerpt_drops_diagram_labels_and_keeps_sentences():
    """그림에서 읽힌 짧은 낱말 줄은 빼고, 제목과 문장만 남긴다."""
    from app.graph.nodes import clean_excerpt

    raw = "머리말\n# 예시 제목(Example Title)\n예시는 설명을 돕기 위해 지어낸 문장입니다.\n상자\n화살표\n상자\n상자\n입력 출력\n두 번째 문장도 끝까지 적혀 있습니다."
    assert clean_excerpt(raw) == "예시 제목(Example Title)\n예시는 설명을 돕기 위해 지어낸 문장입니다.\n두 번째 문장도 끝까지 적혀 있습니다."
    assert clean_excerpt("상자\n화살표\n상자") == "상자 · 화살표"  # 문장이 하나도 없으면 낱말을 한 줄로
    long = clean_excerpt("가나다라마바사 아자차카타파하 문장입니다. " * 30)
    assert len(long) <= 301 and long.endswith("…")


def test_excerpt_flattens_table_rows():
    from app.graph.nodes import clean_excerpt

    raw = "# 예시 표\n| 이름 | 뜻 |\n| --- | --- |\n| 가나다(abc) | 지어낸 설명을 적은 칸입니다 |\n| 묶음 | 묶음 | 같은 칸이 반복된 줄 |"
    assert clean_excerpt(raw) == "예시 표\n이름 · 뜻\n가나다(abc) · 지어낸 설명을 적은 칸입니다\n묶음 · 같은 칸이 반복된 줄"
