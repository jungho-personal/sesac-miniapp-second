"""DB 연결. search_path 를 이 앱의 스키마로 고정한다.

- 이름을 한정하지 않은 표(LangGraph 체크포인터 표 포함)는 맨 앞 스키마에 만들어진다.
- 뒤에 public 을 두는 까닭은 pgvector 의 vector 형식이 거기에 있기 때문이다.
"""

import psycopg
from pgvector.psycopg import register_vector, register_vector_async
from psycopg_pool import AsyncConnectionPool

from app.config import Settings, get_settings
from app.db.schema import check_schema


def _options(settings: Settings) -> str:
    return f"-c search_path={check_schema(settings.db_schema)},public"


def connect(settings: Settings | None = None, *, autocommit: bool = False) -> psycopg.Connection:
    settings = settings or get_settings()
    conn = psycopg.connect(settings.database_url, options=_options(settings), autocommit=autocommit)
    register_vector(conn)
    return conn


def async_pool(settings: Settings | None = None, *, max_size: int = 10) -> AsyncConnectionPool:
    """열지 않은 풀을 돌려준다. 쓰는 쪽에서 `await pool.open()` 한다."""
    settings = settings or get_settings()
    return AsyncConnectionPool(
        settings.database_url,
        kwargs={"options": _options(settings), "autocommit": True},
        configure=register_vector_async,
        min_size=1,
        max_size=max_size,
        open=False,
    )
