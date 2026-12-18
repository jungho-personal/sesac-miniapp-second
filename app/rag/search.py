"""검색: 의미 검색 + 키워드 검색 → 순위 합치기(RRF) → 리랭킹 → 섹션으로 넓히기."""

import re
from dataclasses import dataclass

from pgvector import Vector

from app.config import Settings
from app.rag.keywords import tokenize_ko

CANDIDATES = 20  # 검색마다 뽑는 후보 수
MERGED = 10  # 순위를 합친 뒤 남기는 수
TOP_N = 4  # 답에 쓰는 쪽 수
EXPAND_BUDGET = 6000  # 넓힌 뒤 전체 글자 수 한도

_COLS = "c.id, c.day, d.title, c.page, c.section, c.section_seq, c.document_id, c.content"
_FROM = "FROM chunks c JOIN documents d ON d.id = c.document_id"


@dataclass
class Doc:
    chunk_id: int
    day: int | None
    title: str
    page: int
    section: str
    section_seq: int
    document_id: int
    content: str
    score: float = 0.0


@dataclass
class Retrieved:
    docs: list[Doc]  # 답 쓰기에 넘길, 섹션으로 넓힌 목록
    cited: list[Doc]  # 검색에서 고른 쪽 (출처로 표시)
    top_similarity: float  # 의미 검색 1위의 코사인 유사도


def _doc(row) -> Doc:
    return Doc(*row[:8], score=float(row[8]) if len(row) > 8 else 0.0)


def rrf(rankings: list[list[int]], k: int = 60) -> list[tuple[int, float]]:
    """순위마다 1/(k+순위)를 더한다. 두 검색에 모두 나온 문서가 위로 올라온다."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: -kv[1])  # 동점이면 먼저 나온 순서


async def vector_search(conn, qvec: list[float], limit: int = CANDIDATES, day: int | None = None) -> list[Doc]:
    v = Vector(qvec)
    cur = await conn.execute(
        f"SELECT {_COLS}, 1 - (c.embedding <=> %s) AS score {_FROM}"
        " WHERE (%s::int IS NULL OR c.day = %s) ORDER BY c.embedding <=> %s LIMIT %s",
        (v, day, day, v, limit),
    )
    return [_doc(r) for r in await cur.fetchall()]


def _tsquery(query: str) -> str:
    words = [re.sub(r"[^\w]", "", w) for w in tokenize_ko(query).split()]
    return " | ".join(dict.fromkeys(w for w in words if w))


async def keyword_search(conn, query: str, limit: int = CANDIDATES, day: int | None = None) -> list[Doc]:
    tsq = _tsquery(query)
    if not tsq:
        return []
    cur = await conn.execute(
        f"SELECT {_COLS}, ts_rank(c.tokens, q) AS score {_FROM}, to_tsquery('simple', %s) q"
        " WHERE c.tokens @@ q AND (%s::int IS NULL OR c.day = %s) ORDER BY score DESC, c.id LIMIT %s",
        (tsq, day, day, limit),
    )
    return [_doc(r) for r in await cur.fetchall()]


async def expand_sections(conn, docs: list[Doc], budget: int = EXPAND_BUDGET) -> list[Doc]:
    """고른 쪽마다 같은 섹션의 쪽을 가까운 것부터 붙인다. 전체 길이가 budget 을 넘지 않게 한다."""
    picked = {d.chunk_id: d for d in docs}
    total = sum(len(d.content) for d in picked.values())
    neighbours: list[tuple[int, Doc]] = []  # (고른 쪽과의 거리, 쪽)
    for d in docs:
        cur = await conn.execute(
            f"SELECT {_COLS} {_FROM} WHERE c.document_id = %s AND c.section_seq = %s",
            (d.document_id, d.section_seq),
        )
        for row in await cur.fetchall():
            n = _doc(row)
            neighbours.append((abs(n.page - d.page), n))
    for _, n in sorted(neighbours, key=lambda x: (x[0], x[1].document_id, x[1].page, x[1].chunk_id)):
        if n.chunk_id in picked:
            continue
        if total + len(n.content) > budget:
            continue
        picked[n.chunk_id] = n
        total += len(n.content)
    return sorted(picked.values(), key=lambda d: (d.document_id, d.page, d.chunk_id))


async def retrieve(pool, question: str, day: int | None, models, settings: Settings) -> Retrieved:
    """검색 전체. DB 연결은 SQL 을 돌릴 때만 빌린다.

    임베딩과 리랭킹은 몇 초씩 걸리는 외부 호출이라, 그동안 연결을 쥐고 있으면
    동시에 질문하는 사람이 몇 명만 돼도 연결 풀이 바닥난다.
    """
    from app.rag import embed, rerank as rerank_mod

    qvec = await embed.aembed_query(question)
    async with pool.connection() as conn:
        by_vector = await vector_search(conn, qvec, CANDIDATES, day)
        by_keyword = await keyword_search(conn, question, CANDIDATES, day) if settings.use_hybrid else []
    top_similarity = by_vector[0].score if by_vector else 0.0
    found = {d.chunk_id: d for d in by_vector}

    if settings.use_hybrid:
        for d in by_keyword:
            found.setdefault(d.chunk_id, d)
        order = [i for i, _ in rrf([[d.chunk_id for d in by_vector], [d.chunk_id for d in by_keyword]])]
    else:
        order = [d.chunk_id for d in by_vector]
    candidates = [found[i] for i in order[:MERGED]]

    if settings.use_rerank:
        cited = await rerank_mod.rerank(question, candidates, models.decision, TOP_N)
    else:
        cited = candidates[:TOP_N]

    if settings.use_section_expand:
        async with pool.connection() as conn:
            docs = await expand_sections(conn, cited)
    else:
        docs = list(cited)
    return Retrieved(docs=docs, cited=cited, top_similarity=top_similarity)


async def fetch_day(conn, day: int) -> list[Doc]:
    """그 일차의 모든 쪽을 문서, 쪽 순서로 가져온다(일차 요약용)."""
    cur = await conn.execute(
        f"SELECT {_COLS} {_FROM} WHERE c.day = %s ORDER BY c.document_id, c.page, c.id", (day,)
    )
    return [_doc(r) for r in await cur.fetchall()]
