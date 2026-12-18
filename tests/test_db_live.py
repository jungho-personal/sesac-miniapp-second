"""실제 DB 가 필요한 테스트. 실행: uv run pytest -m db tests/test_db_live.py"""

import psycopg
import pytest

from app.config import get_settings
from app.db.conn import connect
from indexing import setup_db

pytestmark = pytest.mark.db


def test_setup_creates_tables():
    assert setup_db.main() == 0
    assert setup_db.main() == 0  # 두 번 실행해도 된다
    schema = get_settings().db_schema
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = %s AND table_name = 'chunks'",
            (schema,),
        ).fetchone()
        ckpt = conn.execute(
            "SELECT table_schema FROM information_schema.tables WHERE table_name = 'checkpoints'"
            " AND table_schema = %s",
            (schema,),
        ).fetchone()
    assert row is not None
    assert ckpt is not None  # 체크포인터 표도 이 앱의 스키마에 생긴다


def test_search_path():
    with connect() as conn:
        path = conn.execute("SHOW search_path").fetchone()[0]
    assert path.replace(" ", "").startswith(get_settings().db_schema + ",")


def test_cannot_touch_public():
    with connect() as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE public.zz_probe (x int)")
