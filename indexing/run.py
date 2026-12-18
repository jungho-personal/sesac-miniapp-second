"""강의자료 PDF 를 파싱, 청크, 임베딩해 DB 에 넣는다. 로컬에서 실행한다.

실행: uv run python -m indexing.run [--rebuild] [--only 파일이름] [--dry-run] [--reuse-parsed-from 스키마]

- 파일 내용의 해시를 기록해, 이미 넣은 파일은 건너뛴다(어느 컴퓨터에서 돌려도 같다).
- 같은 이름의 파일이 바뀌었으면 옛 청크를 지우고 새로 넣는다.
"""

import argparse
import hashlib
import sys
from pathlib import Path
from typing import Callable

from pgvector import Vector
from psycopg import sql
from psycopg.types.json import Jsonb

from app.config import get_settings
from app.db.conn import connect
from app.db.schema import check_schema
from app.rag.keywords import tokenize_ko
from indexing.chunking import Element, build_chunks
from indexing.naming import parse_filename
from indexing.parse import elements_from_raw


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def plan_actions(files: dict[str, str], existing: dict[str, str], rebuild: bool = False) -> dict[str, str]:
    """파일 이름 → 해시 두 사전을 받아 파일마다 할 일을 정한다."""
    actions = {}
    for name, digest in files.items():
        if name not in existing:
            actions[name] = "add"
        elif rebuild or existing[name] != digest:
            actions[name] = "replace"
        else:
            actions[name] = "skip"
    return actions


def select_files(names: list[str], include_notices: bool = False) -> list[str]:
    """넣을 파일을 고른다. 기본으로는 'N일차 …' 강의 파일만 넣고, OT 나 커리큘럼 같은 안내 자료는 뺀다."""
    if include_notices:
        return list(names)
    return [n for n in names if parse_filename(n).kind == "강의"]


def index_file(
    conn,
    name: str,
    digest: str,
    embedding_model: str,
    parse_fn: Callable[[], tuple[list[Element], dict]],
    embed_fn: Callable[[list[str]], list[list[float]]],
) -> tuple[int, int]:
    """파일 하나를 한 트랜잭션으로 넣는다. (쪽 수, 청크 수)를 돌려준다."""
    meta = parse_filename(name)
    elements, raw = parse_fn()
    chunks = build_chunks(elements, meta)
    vectors = embed_fn([c.embed_text for c in chunks]) if chunks else []
    page_count = max((e.page for e in elements), default=0)

    with conn.transaction():
        conn.execute("DELETE FROM documents WHERE file_name = %s", (name,))  # 청크는 함께 지워진다
        doc_id = conn.execute(
            "INSERT INTO documents (file_name, file_hash, day, title, kind, page_count, embedding_model, parsed)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (name, digest, meta.day, meta.title, meta.kind, page_count, embedding_model, Jsonb(raw)),
        ).fetchone()[0]
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO chunks (document_id, day, page, section, section_seq, content, tokens, embedding)"
                " VALUES (%s, %s, %s, %s, %s, %s, to_tsvector('simple', %s), %s)",
                [
                    (doc_id, meta.day, c.page, c.section, c.section_seq, c.content,
                     tokenize_ko(c.content), Vector(v))
                    for c, v in zip(chunks, vectors)
                ],
            )
    return page_count, len(chunks)


def _reused_parse(conn, schema: str, digest: str):
    row = conn.execute(
        sql.SQL("SELECT parsed FROM {} WHERE file_hash = %s").format(sql.Identifier(schema, "documents")),
        (digest,),
    ).fetchone()
    return row[0] if row and row[0] else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="강의자료 인덱싱")
    ap.add_argument("--rebuild", action="store_true", help="모든 파일을 다시 넣는다")
    ap.add_argument("--only", help="이 이름의 파일만 처리한다")
    ap.add_argument("--dry-run", action="store_true", help="API 를 부르지 않고 할 일만 보여 준다")
    ap.add_argument("--reuse-parsed-from", help="이 스키마에 저장된 파싱 결과를 다시 쓴다")
    ap.add_argument("--include-notices", action="store_true", help="OT, 커리큘럼 같은 안내 자료도 넣는다")
    args = ap.parse_args(argv)

    settings = get_settings()
    folder = Path(settings.lecture_dir)
    if not settings.lecture_dir or not folder.is_dir():
        print("LECTURE_DIR 에 강의자료 폴더 경로를 넣어 주세요.")
        return 1
    if args.reuse_parsed_from:
        check_schema(args.reuse_parsed_from)

    paths = {p.name: p for p in sorted(folder.glob("*.pdf"))}
    if not args.only:
        keep = set(select_files(list(paths), args.include_notices))
        for name in sorted(set(paths) - keep):
            print(f"{name} · 안내 자료라 제외")
        paths = {n: p for n, p in paths.items() if n in keep}
    if args.only:
        if args.only not in paths:
            print(f"파일을 찾을 수 없습니다: {args.only}")
            return 1
        paths = {args.only: paths[args.only]}
    hashes = {name: file_hash(p) for name, p in paths.items()}

    from app.rag.embed import embed_passages  # 키가 필요한 모듈은 늦게 불러온다
    from indexing.parse import parse_pdf

    with connect() as conn:
        existing = dict(conn.execute("SELECT file_name, file_hash FROM documents").fetchall())
        actions = plan_actions(hashes, existing, rebuild=args.rebuild)
        conn.commit()
        failed = 0
        for name, action in actions.items():
            if action == "skip" or args.dry_run:
                print(f"{name} · {action}")
                continue

            def parse_fn(name=name):
                if args.reuse_parsed_from:
                    raw = _reused_parse(conn, args.reuse_parsed_from, hashes[name])
                    if raw:
                        return elements_from_raw(raw), raw
                return parse_pdf(paths[name])

            try:
                pages, n = index_file(
                    conn, name, hashes[name], settings.embed_passage_model, parse_fn, embed_passages
                )
                conn.commit()
                print(f"{name} · {pages}쪽 · 청크 {n}개 · {action}")
            except Exception as e:  # 한 파일이 실패해도 나머지는 계속한다
                conn.rollback()
                failed += 1
                print(f"{name} · 실패: {type(e).__name__}: {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
