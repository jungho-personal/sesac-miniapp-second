"""웹 보완 에이전트의 도구와 출처 뽑기 테스트. 실제 웹 검색은 하지 않는다."""

from app.graph.web_agent import LECTURE_EMPTY, LECTURE_FAILED, collect, make_search_lecture_tool
from app.rag.search import Doc, Retrieved
from tests.fakes import FakePool


def _tool(retrieve_fn):
    return make_search_lecture_tool(FakePool(), models=None, settings=None, retrieve_fn=retrieve_fn)


async def test_search_lecture_tool_returns_notice_on_error():
    async def boom(conn, question, day, models, settings):
        raise RuntimeError("DB 끊김")

    assert await _tool(boom).ainvoke({"query": "아무거나"}) == LECTURE_FAILED


async def test_search_lecture_tool_returns_notice_when_empty():
    async def none(conn, question, day, models, settings):
        return Retrieved(docs=[], cited=[], top_similarity=0.0)

    assert await _tool(none).ainvoke({"query": "아무거나"}) == LECTURE_EMPTY


async def test_search_lecture_tool_formats_found_pages():
    async def found(conn, question, day, models, settings):
        d = Doc(chunk_id=1, day=3, title="예시 강의", page=7, section="가", section_seq=1, document_id=1,
                content="지어낸 본문")
        return Retrieved(docs=[d], cited=[d], top_similarity=0.9)

    out = await _tool(found).ainvoke({"query": "아무거나"})
    assert "3일차" in out and "7쪽" in out and "지어낸 본문" in out


def test_collect_joins_text_and_dedupes_sources():
    content = [
        {"type": "thinking", "thinking": "생각"},
        {"type": "server_tool_use", "name": "web_search", "input": {"query": "q"}},
        {"type": "text", "text": "첫 문장 "},
        {"type": "text", "text": "둘째 문장.", "citations": [
            {"url": "https://example.com/a", "title": "문서 가"},
            {"url": "https://example.com/a", "title": "문서 가"},
            {"url": "javascript:alert(1)", "title": "나쁜 주소"},
            {"url": "https://example.com/b", "title": ""},
        ]},
    ]
    text, sources = collect(content)
    assert text == "첫 문장 둘째 문장."
    assert sources == [{"title": "문서 가", "url": "https://example.com/a"},
                       {"title": "https://example.com/b", "url": "https://example.com/b"}]


def test_collect_plain_string_has_no_sources():
    assert collect("그냥 글") == ("그냥 글", [])


async def test_search_lecture_tool_numbers_new_pages_after_known_ones():
    """도구가 새로 찾은 쪽은 이미 받은 근거 번호 뒤에 이어 붙이고, 같은 쪽은 다시 세지 않는다."""
    async def found(conn, question, day, models, settings):
        ds = [Doc(chunk_id=i, day=3, title="예시 강의", page=i, section="가", section_seq=1, document_id=1,
                  content=f"지어낸 본문 {i}") for i in (1, 5)]
        return Retrieved(docs=ds, cited=ds, top_similarity=0.9)

    known = [{"n": 1, "chunk_id": 1, "day": 3, "title": "예시 강의", "page": 1, "section": "가", "content": "지어낸 본문 1"}]
    tool = make_search_lecture_tool(FakePool(), None, None, retrieve_fn=found, known=known)
    out = await tool.ainvoke({"query": "아무거나"})
    assert "[근거 1]" in out and "[근거 2]" in out and "[근거 3]" not in out
    assert [(d["n"], d["chunk_id"]) for d in known] == [(1, 1), (2, 5)]


def test_drop_cut_line_removes_unfinished_last_line():
    from app.graph.web_agent import drop_cut_line

    assert drop_cut_line("첫 문단입니다.\n- **가**: 설명입니다.\n- **나**:") == "첫 문단입니다.\n- **가**: 설명입니다."
    assert drop_cut_line("끝까지 쓴 답입니다 [근거 1].") == "끝까지 쓴 답입니다 [근거 1]."
    assert drop_cut_line("한 줄뿐인데 잘린") == "한 줄뿐인데 잘린"  # 버리면 남는 게 없을 때는 그대로 둔다
