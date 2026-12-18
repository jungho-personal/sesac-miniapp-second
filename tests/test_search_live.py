"""실제 DB 가 필요한 검색 테스트. 실행: uv run pytest -m db tests/test_search_live.py

다른 자료와 섞이지 않게 일차 999 의 시험용 문서만 넣고, 끝나면 지운다.
"""

import pytest
from pgvector import Vector

from app.db.conn import async_pool
from app.rag.keywords import tokenize_ko
from app.rag.search import expand_sections, keyword_search, vector_search

pytestmark = pytest.mark.db
DAY = 999
NAME = "zz-test-search.pdf"


def unit(i):
    v = [0.0] * 1024
    v[i] = 1.0
    return v


@pytest.fixture
async def conn():
    pool = async_pool(max_size=1)
    await pool.open()
    async with pool.connection() as c:
        await c.execute("DELETE FROM documents WHERE file_name = %s", (NAME,))
        cur = await c.execute(
            "INSERT INTO documents (file_name, file_hash, day, title, kind, page_count, embedding_model)"
            " VALUES (%s, 'zz-test-search-hash', %s, '시험 문서', '강의', 6, 'm') RETURNING id", (NAME, DAY))
        doc_id = (await cur.fetchone())[0]
        for page in range(1, 7):
            seq = 1 if page <= 3 else 2
            content = ("낱말은 중요하다 " if page == 2 else f"시험용 글 {page} ") * 5
            await c.execute(
                "INSERT INTO chunks (document_id, day, page, section, section_seq, content, tokens, embedding)"
                " VALUES (%s, %s, %s, %s, %s, %s, to_tsvector('simple', %s), %s)",
                (doc_id, DAY, page, f"섹션 {seq}", seq, content, tokenize_ko(content), Vector(unit(page))))
        try:
            yield c
        finally:
            await c.execute("DELETE FROM documents WHERE file_name = %s", (NAME,))
    await pool.close()


async def test_day_filter(conn):
    docs = await vector_search(conn, unit(1), limit=20, day=DAY)
    assert len(docs) == 6 and {d.day for d in docs} == {DAY}
    assert docs[0].page == 1 and docs[0].score > 0.99


async def test_expand_adds_same_section_only(conn):
    picked = [d for d in await vector_search(conn, unit(1), limit=1, day=DAY)]
    out = await expand_sections(conn, picked)
    assert [d.page for d in out] == [1, 2, 3]


async def test_expand_respects_budget(conn):
    picked = [d for d in await vector_search(conn, unit(1), limit=1, day=DAY)]
    out = await expand_sections(conn, picked, budget=1)
    assert [d.page for d in out] == [1]


async def test_keyword_search_matches_particle_form(conn):
    docs = await keyword_search(conn, "낱말", day=DAY)
    assert [d.page for d in docs] == [2]
