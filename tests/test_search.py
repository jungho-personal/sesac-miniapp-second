from app.rag.search import rrf


def test_rrf_example_from_spec():
    # 의미 검색 A,B,C,D,E / 키워드 검색 D,C → D, C 가 위로, A 가 3위
    order = [i for i, _ in rrf([[1, 2, 3, 4, 5], [4, 3]])]
    assert order[:3] == [4, 3, 1]


def test_rrf_scores():
    scores = dict(rrf([[7], [7]]))
    assert abs(scores[7] - 2 / 61) < 1e-9


def test_rrf_empty():
    assert rrf([[], []]) == []
