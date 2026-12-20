"""새 강의자료를 개발 DB 와 운영 DB 에 한 번에 넣는다. 로컬에서 실행한다.

실행: uv run python -m indexing.update [--dry-run] [--yes] [--only 파일이름]

1. 강의자료 폴더(LECTURE_DIR)에서 새 파일과 바뀐 파일을 찾아 할 일을 먼저 보여 준다.
2. 물어본 뒤 개발 스키마에 넣고, 이어서 운영 스키마에 넣는다(개발에서 파싱한 결과를 다시 쓴다).
3. 운영 DB 에 들어 있는 파일과 청크 수를 보여 준다.

앱은 질문마다 DB 를 읽으므로 넣고 나면 바로 반영된다. 서버를 다시 배포할 필요가 없다.
"""

import argparse
import os
import sys
from typing import Callable

from app.config import get_settings
from app.db.conn import connect
from indexing import run as indexing_run

DEV, PROD = "review_dev", "review"


def steps(only: str | None = None) -> list[tuple[str, list[str]]]:
    """(스키마, indexing.run 에 넘길 인자) 를 실행 순서대로 돌려준다. 개발이 먼저다."""
    extra = ["--only", only] if only else []
    return [(DEV, [*extra]), (PROD, ["--reuse-parsed-from", DEV, *extra])]


def _use_schema(schema: str) -> None:
    os.environ["DB_SCHEMA"] = schema  # 환경 변수가 .env 보다 먼저다
    get_settings.cache_clear()


def run_indexing(schema: str, argv: list[str]) -> int:
    _use_schema(schema)
    return indexing_run.main(argv)


def summary(schema: str) -> str:
    _use_schema(schema)
    with connect() as conn:
        docs, chunks, missing = conn.execute(
            "SELECT (SELECT count(*) FROM documents), (SELECT count(*) FROM chunks),"
            " (SELECT count(*) FROM chunks WHERE embedding IS NULL)"
        ).fetchone()
        days = [r[0] for r in conn.execute(
            "SELECT DISTINCT day FROM documents WHERE day IS NOT NULL ORDER BY day").fetchall()]
    return f"파일 {docs}개 · 청크 {chunks}개 · 임베딩 빠진 청크 {missing}개 · 들어 있는 일차: {', '.join(map(str, days))}"


def main(
    argv: list[str] | None = None,
    run_fn: Callable[[str, list[str]], int] = run_indexing,
    summary_fn: Callable[[str], str] = summary,
    ask_fn: Callable[[str], str] = input,
) -> int:
    ap = argparse.ArgumentParser(description="새 강의자료를 개발 DB 와 운영 DB 에 넣는다")
    ap.add_argument("--dry-run", action="store_true", help="할 일만 보여 주고 끝낸다")
    ap.add_argument("--yes", action="store_true", help="묻지 않고 바로 넣는다")
    ap.add_argument("--only", help="이 이름의 파일만 처리한다")
    args = ap.parse_args(argv)
    plan = steps(args.only)

    for schema, extra in plan:
        print(f"\n== 미리 보기: {schema} ==")
        if run_fn(schema, [*extra, "--dry-run"]) != 0:
            print("미리 보기에서 멈췄습니다. 위 안내를 확인해 주세요.")
            return 1
    if args.dry_run:
        return 0

    if not args.yes:
        reply = ask_fn("\nadd, replace 로 표시된 파일을 개발 DB 와 운영 DB 에 넣을까요? (y/N) ")
        if reply.strip().lower() not in ("y", "yes", "ㅛ"):
            print("그만둡니다. 바뀐 것은 없습니다.")
            return 0

    (dev, dev_args), (prod, prod_args) = plan
    print(f"\n== 넣기: {dev} ==")
    if run_fn(dev, dev_args) != 0:
        print("개발 DB 에 넣다가 실패했습니다. 운영에는 넣지 않았습니다.")
        return 1
    print(f"\n== 넣기: {prod} ==")
    if run_fn(prod, prod_args) != 0:
        print("운영 DB 에 넣다가 실패한 파일이 있습니다. 같은 명령을 다시 실행하면 남은 파일만 넣습니다.")
        return 1

    print(f"\n== 운영 DB({prod}) 상태 ==")
    print(summary_fn(prod))
    print("끝났습니다. 앱은 DB 를 바로 읽으므로 배포는 필요 없습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
