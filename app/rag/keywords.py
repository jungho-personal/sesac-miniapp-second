"""한국어 낱말 나누기. 인덱싱과 검색이 같은 함수를 써야 낱말이 맞는다."""

from functools import lru_cache

from kiwipiepy import Kiwi

# 형태소 분석기가 쪼개 버리는 수업 용어. 한 낱말로 다루도록 등록한다.
USER_WORDS = (
    "리랭킹", "리랭커", "임베딩", "청크", "청킹", "체크포인터", "하이브리드", "골든셋",
    "프롬프트", "컨텍스트", "토큰", "에이전트", "라우터", "라우팅", "파싱", "벡터",
    "인덱싱", "메타데이터", "환각", "바이브코딩", "스키마", "노드", "엣지",
)

# 명사, 어근, 외국어, 숫자, 한자와 동사·형용사 어간만 남긴다
_KEEP_EXACT = {"NNG", "NNP", "XR", "SL", "SN", "SH"}
_KEEP_PREFIX = ("VV", "VA")


@lru_cache(maxsize=1)
def _kiwi() -> Kiwi:
    kiwi = Kiwi()
    for word in USER_WORDS:
        kiwi.add_user_word(word, "NNG")
    return kiwi


def tokenize_ko(text: str) -> str:
    """검색에 쓸 낱말만 골라 소문자로 바꾸고 공백으로 잇는다."""
    if not text.strip():
        return ""
    out = []
    for tok in _kiwi().tokenize(text):
        if tok.tag in _KEEP_EXACT or tok.tag.startswith(_KEEP_PREFIX):
            out.append(tok.form.lower())
    return " ".join(out)
