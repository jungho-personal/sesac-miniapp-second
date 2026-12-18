from indexing.run import plan_actions


def test_plan_actions():
    files = {"a.pdf": "h1", "b.pdf": "h2-new", "c.pdf": "h3"}
    existing = {"a.pdf": "h1", "b.pdf": "h2-old"}
    assert plan_actions(files, existing) == {"a.pdf": "skip", "b.pdf": "replace", "c.pdf": "add"}


def test_plan_actions_rebuild_replaces_everything():
    files = {"a.pdf": "h1", "c.pdf": "h3"}
    assert plan_actions(files, {"a.pdf": "h1"}, rebuild=True) == {"a.pdf": "replace", "c.pdf": "add"}


def test_select_files_skips_notice_files_by_default():
    from indexing.run import select_files

    names = ["10일차 Tool Calling.pdf", "[기관]과정 커리큘럼.pdf", "과정 개강 OT.pdf", "1일차 과정 소개.pdf"]
    assert select_files(names) == ["10일차 Tool Calling.pdf", "1일차 과정 소개.pdf"]
    assert select_files(names, include_notices=True) == names


# ---------- 실제 DB 가 필요한 테스트 ----------

import pytest  # noqa: E402

from indexing.chunking import Element  # noqa: E402


def _fake_parse(text):
    def parse():
        els = [Element(1, "paragraph", text + " 가나다라마 " * 30), Element(2, "paragraph", "둘째 쪽 " * 40)]
        return els, {"elements": [{"page": e.page, "category": e.category, "text": e.text} for e in els]}
    return parse


def _fake_embed(texts):
    return [[1.0] + [0.0] * 1023 for _ in texts]


@pytest.fixture
def db():
    from app.db.conn import connect

    with connect() as conn:
        conn.execute("DELETE FROM documents WHERE file_name LIKE 'zz-test-%'")
        conn.commit()
        yield conn
        conn.rollback()
        conn.execute("DELETE FROM documents WHERE file_name LIKE 'zz-test-%'")
        conn.commit()


@pytest.mark.db
def test_same_file_twice_is_skipped(db):
    from indexing.run import index_file

    index_file(db, "zz-test-a.pdf", "hash-1", "m", _fake_parse("처음"), _fake_embed)
    db.commit()
    existing = dict(db.execute("SELECT file_name, file_hash FROM documents WHERE file_name LIKE 'zz-test-%'").fetchall())
    assert plan_actions({"zz-test-a.pdf": "hash-1"}, existing) == {"zz-test-a.pdf": "skip"}
    assert db.execute("SELECT count(*) FROM documents WHERE file_name = 'zz-test-a.pdf'").fetchone()[0] == 1


@pytest.mark.db
def test_changed_file_replaces_chunks(db):
    from indexing.run import index_file

    index_file(db, "zz-test-a.pdf", "hash-1", "m", _fake_parse("처음"), _fake_embed)
    db.commit()
    old_ids = {r[0] for r in db.execute(
        "SELECT c.id FROM chunks c JOIN documents d ON d.id = c.document_id WHERE d.file_name = 'zz-test-a.pdf'")}
    index_file(db, "zz-test-a.pdf", "hash-2", "m", _fake_parse("수정본"), _fake_embed)
    db.commit()
    rows = db.execute(
        "SELECT c.id, c.content FROM chunks c JOIN documents d ON d.id = c.document_id"
        " WHERE d.file_name = 'zz-test-a.pdf'").fetchall()
    assert old_ids and not old_ids & {r[0] for r in rows}
    assert any("수정본" in r[1] for r in rows) and not any("처음" in r[1] for r in rows)
    assert db.execute("SELECT count(*) FROM documents WHERE file_name = 'zz-test-a.pdf'").fetchone()[0] == 1
