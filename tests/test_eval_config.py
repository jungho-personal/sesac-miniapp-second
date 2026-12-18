from eval.run_eval import VARIANTS, apply_variant, doc_hit, summarize
from tests.test_auth import make_settings


def test_variants_cover_spec():
    assert set(VARIANTS) == {"baseline", "hybrid", "rerank", "both", "both_expand"}


def test_apply_variant_overrides_settings():
    s = apply_variant(make_settings(), "hybrid")
    assert (s.use_hybrid, s.use_rerank, s.use_section_expand) == (True, False, False)
    s = apply_variant(make_settings(), "both_expand")
    assert (s.use_hybrid, s.use_rerank, s.use_section_expand) == (True, True, True)


def test_doc_hit_matches_file_name_to_cited_title():
    cited = [{"day": 9, "title": "예시 강의"}]
    assert doc_hit("9일차 예시 강의.pdf", cited) is True
    assert doc_hit("8일차 다른 강의.pdf", cited) is False
    assert doc_hit(None, cited) is None


def test_summarize_averages_and_skips_missing():
    rows = [
        {"in_scope": True, "scores": {"faithfulness": 1.0, "answer_correctness": 0.5}, "hit": True},
        {"in_scope": True, "scores": {"faithfulness": 0.5, "answer_correctness": None}, "hit": False},
        {"in_scope": False, "refused": True, "scores": {}},
        {"in_scope": False, "refused": False, "scores": {}},
    ]
    out = summarize(rows)
    assert out["faithfulness"] == 0.75 and out["answer_correctness"] == 0.5
    assert out["doc_hit"] == 0.5 and out["out_of_scope_refused"] == 0.5


def test_pick_spread_takes_from_every_file_first():
    import random

    from eval.make_golden import pick_spread

    rows = [("a.pdf", i) for i in range(5)] + [("b.pdf", i) for i in range(5)] + [("c.pdf", 0)]
    out = pick_spread(rows, 4, random.Random(1))
    assert len(out) == 4 and {r[0] for r in out} == {"a.pdf", "b.pdf", "c.pdf"}
    assert len(pick_spread(rows, 99, random.Random(1))) == 11


async def test_with_retry_retries_then_gives_up():
    from eval.run_eval import with_retry

    calls = []

    async def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("끊김")
        return "ok"

    assert await with_retry(flaky, attempts=3, delay=0) == "ok" and len(calls) == 3

    async def dead():
        raise ConnectionError("끊김")

    import pytest
    with pytest.raises(ConnectionError):
        await with_retry(dead, attempts=2, delay=0)


def test_summarize_skips_failed_rows():
    rows = [{"in_scope": True, "scores": {"faithfulness": 1.0}, "hit": True},
            {"in_scope": True, "error": "ConnectionError", "scores": {}, "hit": None}]
    out = summarize(rows)
    assert out["faithfulness"] == 1.0 and out["failed_items"] == 1
