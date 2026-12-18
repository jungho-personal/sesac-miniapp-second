"""스키마와 표를 만든다. 여러 번 실행해도 된다.

실행: uv run python -m indexing.setup_db
"""

import sys

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row

from app.config import get_settings
from app.db.conn import _options
from app.db.schema import MIN_PGVECTOR, parse_version, schema_statements


def main() -> int:
    settings = get_settings()
    schema = settings.db_schema
    # 체크포인터가 CREATE INDEX CONCURRENTLY 를 쓰므로 자동 커밋 연결이 필요하다
    with psycopg.connect(
        settings.database_url, options=_options(settings), autocommit=True, row_factory=dict_row
    ) as conn:
        row = conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
        if row is None:
            print("pgvector 확장이 설치되어 있지 않습니다. DB 관리자 계정으로 먼저 설치해 주세요.")
            return 1
        version = parse_version(row["extversion"])
        if version < MIN_PGVECTOR:
            need = ".".join(map(str, MIN_PGVECTOR))
            print(f"pgvector {row['extversion']} 은 너무 낮습니다. {need} 이상이 필요합니다.")
            return 1

        stmts = schema_statements(schema)
        exists = conn.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema,)).fetchone()
        if exists:
            # 전용 계정은 DB 에 스키마를 새로 만들 권한이 없다. 이미 있으면 CREATE SCHEMA 를 건너뛴다.
            stmts = stmts[1:]
        for stmt in stmts:
            conn.execute(stmt)
        PostgresSaver(conn).setup()

        tables = conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = %s ORDER BY 1",
            (schema,),
        ).fetchall()
    print(f"pgvector {row['extversion']} · 스키마 {schema} · 표 {len(tables)}개")
    for t in tables:
        print(f"  - {t['table_name']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
