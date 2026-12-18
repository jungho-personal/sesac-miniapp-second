import pytest

from app.db.schema import MIN_PGVECTOR, parse_version, schema_statements


def render(stmts):  # 연결 없이 문자열로 바꿔 검사
    return "\n".join(s.as_string(None) for s in stmts)


def test_every_table_is_schema_qualified():
    text = render(schema_statements("review_dev"))
    assert '"review_dev"."chunks"' in text and "vector(1024)" in text
    assert '"public".' not in text and "inboxpilot" not in text


def test_rejects_unknown_schema():
    with pytest.raises(ValueError):
        schema_statements("public")


def test_parse_version():
    assert parse_version("0.8.0") == (0, 8, 0) and parse_version("0.4.1") < MIN_PGVECTOR
