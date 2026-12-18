import asyncio
import sys

import pytest

from app.config import Settings


@pytest.fixture(autouse=True)
def _clean_settings_env(monkeypatch):
    """프로세스 환경 변수가 테스트의 Settings 에 섞이지 않게 한다.

    (.env 파일 자체는 get_settings() 가 직접 읽으므로 DB 테스트에는 영향이 없다.)
    """
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


if sys.platform == "win32":
    # psycopg 의 비동기 연결은 Windows 기본 이벤트 루프(Proactor)에서 동작하지 않는다
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
