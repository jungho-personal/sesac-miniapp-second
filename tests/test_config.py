import pytest
from pydantic import ValidationError
from app.config import Settings

BASE = dict(database_url="postgresql://u:p@h/d", upstage_api_key="x", anthropic_api_key="x",
            jwt_secret="s" * 32, answer_model="m", embed_passage_model="p", embed_query_model="q")

def test_default_schema_is_dev():
    assert Settings(_env_file=None, **BASE).db_schema == "review_dev"

@pytest.mark.parametrize("name", ["public", "inboxpilot", "review; drop", "Review", ""])
def test_rejects_other_schemas(name):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **BASE, db_schema=name)

def test_rejects_short_jwt_secret():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{**BASE, "jwt_secret": "short"})


def test_empty_env_value_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("DB_SCHEMA", "")
    monkeypatch.setenv("DAILY_QUESTION_LIMIT", "")
    s = Settings(_env_file=None, **BASE)
    assert s.db_schema == "review_dev" and s.daily_question_limit == 100


def test_defaults_follow_golden_set_evaluation():
    """골든셋 평가(2026-12-18)로 정한 기본값: 하이브리드와 리랭킹은 켜고, 섹션 확장은 끈다."""
    from tests.test_auth import make_settings

    s = make_settings()
    assert (s.use_hybrid, s.use_rerank, s.use_section_expand) == (True, True, False)
    assert s.min_similarity == 0.55
