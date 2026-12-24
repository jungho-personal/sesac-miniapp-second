"""로컬 서버의 로그인 건너뛰기. 운영 앱에는 이 기능이 없어야 한다."""

import re
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import dev_server
from app import auth
from app.config import get_settings
from app.main import create_app
from tests.test_chat_api import make_settings


class Pool:
    @asynccontextmanager
    async def connection(self):
        yield object()


@pytest.fixture
def fake_db(monkeypatch):
    async def upsert(conn, github_id, login):
        return auth.User(id=7, login=login)

    async def denied(request, user):
        return False  # 허용 목록에는 없는 상태

    monkeypatch.setattr(auth, "upsert_user", upsert)
    monkeypatch.setattr(auth, "still_allowed", denied)


def client(app, host="localhost"):
    app.state.pool = Pool()
    return TestClient(app, base_url=f"http://{host}", follow_redirects=False)


def test_login_button_signs_in_without_github(fake_db):
    c = client(dev_server.build_app(make_settings(db_schema="review_dev"), with_lifespan=False))
    page = c.get("/auth/github/login")
    token = re.search(r'"token": "([^"]+)"', page.text).group(1)
    me = c.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json() == {"login": "dev-tester", "is_admin": True}
    again = client(dev_server.build_app(make_settings(db_schema="review_dev"), with_lifespan=False))
    assert again.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200  # 서버를 다시 켜도 유지
    assert c.get("/api/me").status_code == 401  # 토큰 없는 요청은 로컬에서도 거절한다


def test_other_users_still_need_the_allow_list(fake_db):
    s = make_settings(db_schema="review_dev")
    c = client(dev_server.build_app(s, with_lifespan=False))
    other = auth.issue_token(auth.User(id=8, login="dev-tester"), s)
    assert c.get("/api/me", headers={"Authorization": f"Bearer {other}"}).status_code == 401


def test_only_local_address_and_dev_schema(fake_db):
    dev = dev_server.build_app(make_settings(db_schema="review_dev"), with_lifespan=False)
    assert client(dev, "example.com").get("/auth/github/login").status_code == 400
    with pytest.raises(RuntimeError):
        dev_server.build_app(make_settings(db_schema="review"), with_lifespan=False)


def test_production_app_goes_to_github():
    s = make_settings(db_schema="review_dev")
    app = create_app(s, with_lifespan=False)
    app.dependency_overrides[get_settings] = lambda: s
    r = client(app).get("/auth/github/login")
    assert r.status_code == 302 and r.headers["location"].startswith("https://github.com/")
    root = Path(dev_server.__file__).parent
    assert "dev_server" not in (root / "Dockerfile").read_text(encoding="utf-8")  # 배포 이미지에 넣지 않는다
