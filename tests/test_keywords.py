from app.rag.keywords import tokenize_ko


def test_particles_removed():
    assert "리랭킹" in tokenize_ko("리랭킹은 어떻게 하나요?").split()


def test_english_and_numbers_kept_lowercase():
    t = tokenize_ko("RRF 는 60 을 더한다").split()
    assert "rrf" in t and "60" in t


def test_empty_text():
    assert tokenize_ko("   ") == ""
