"""허용 목록 관리. 실행: uv run python -m indexing.allow add|remove|list [아이디]

아이디는 파일에 쓰지 않고 DB 에만 저장한다.
"""

import sys

from app.db.conn import connect

USAGE = "사용법: uv run python -m indexing.allow add|remove|list [GitHub 아이디]"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else ""
    if cmd == "list" and len(args) == 1:
        with connect() as conn:
            rows = conn.execute("SELECT login FROM allowed_logins ORDER BY login").fetchall()
        for (login,) in rows:
            print(login)
        return 0
    if cmd in ("add", "remove") and len(args) == 2 and args[1].strip():
        login = args[1].strip().lower()
        with connect() as conn:
            if cmd == "add":
                conn.execute("INSERT INTO allowed_logins (login) VALUES (%s) ON CONFLICT DO NOTHING", (login,))
                print(f"허용 목록에 추가했습니다: {login}")
            else:
                conn.execute("DELETE FROM allowed_logins WHERE login = %s", (login,))
                print(f"허용 목록에서 뺐습니다: {login}")
        return 0
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
