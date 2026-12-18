"""이 앱 전용 DB 계정을 만든다. 사용자가 자기 터미널에서 한 번 실행한다.

실행: ADMIN_DATABASE_URL 환경 변수에 관리자 접속 주소를 넣고
      uv run python -m indexing.create_role

- review_app 계정을 만들고(이미 있으면 비밀번호만 새로 정함) review, review_dev 스키마를 맡긴다.
- 다른 스키마의 표에는 권한을 주지 않는다.
- 끝에 새 접속 주소를 한 번 출력한다. 이 값을 .env 의 DATABASE_URL 에 적는다.
"""

import os
import secrets
import sys
from urllib.parse import quote

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

ROLE = "review_app"
SCHEMAS = ("review", "review_dev")


def _admin_url() -> str:
    """관리자 접속 주소. `railway run` 이 넣어 주는 변수로도 만들 수 있다."""
    env = os.environ
    for name in ("ADMIN_DATABASE_URL", "DATABASE_PUBLIC_URL"):
        if env.get(name):
            return env[name]
    host, port = env.get("RAILWAY_TCP_PROXY_DOMAIN"), env.get("RAILWAY_TCP_PROXY_PORT")
    if host and port and env.get("PGUSER") and env.get("PGPASSWORD") and env.get("PGDATABASE"):
        return "postgresql://{}:{}@{}:{}/{}".format(
            quote(env["PGUSER"], safe=""), quote(env["PGPASSWORD"], safe=""), host, port, env["PGDATABASE"]
        )
    return ""


def main() -> int:
    admin_url = _admin_url()
    if not admin_url:
        print(
            "관리자 접속 주소를 찾지 못했습니다.\n"
            "Railway 의 DB 서비스에서 TCP Proxy 를 켠 뒤 `railway run uv run python -m indexing.create_role` 로 "
            "실행하거나, ADMIN_DATABASE_URL 환경 변수에 외부 접속 주소를 넣어 주세요."
        )
        return 1

    password = secrets.token_urlsafe(24)
    info = conninfo_to_dict(admin_url)
    role = sql.Identifier(ROLE)

    with psycopg.connect(admin_url, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone()
        verb = "ALTER" if exists else "CREATE"
        conn.execute(
            sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(sql.SQL(verb), role, sql.Literal(password))
        )
        conn.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(info["dbname"]), role)
        )
        for schema in SCHEMAS:
            conn.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION {}").format(
                    sql.Identifier(schema), role
                )
            )
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))

        ext = conn.execute(
            "SELECT e.extversion, n.nspname FROM pg_extension e "
            "JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'vector'"
        ).fetchone()
        can_create_public = conn.execute(
            "SELECT has_schema_privilege(%s, 'public', 'CREATE')", (ROLE,)
        ).fetchone()[0]

    print(f"계정 {ROLE} 준비 완료 ({'비밀번호 변경' if exists else '새로 만듦'}).")
    if ext is None:
        print("주의: pgvector 확장이 없습니다. 관리자 계정으로 CREATE EXTENSION vector 가 필요합니다.")
    else:
        print(f"pgvector {ext[0]} (스키마 {ext[1]})")
        if ext[1] != "public":
            print("주의: vector 형식이 public 이 아닌 스키마에 있습니다. 알려 주세요.")
    if can_create_public:
        print("주의: 이 DB 는 모든 계정이 public 에 표를 만들 수 있게 되어 있습니다. 알려 주세요.")

    url = "postgresql://{}:{}@{}:{}/{}".format(
        ROLE, quote(password, safe=""), info["host"], info.get("port", "5432"), info["dbname"]
    )
    print("\n아래 한 줄을 .env 의 DATABASE_URL 에 적어 주세요 (다른 곳에 붙여 넣지 마세요):")
    print(url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
