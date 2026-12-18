"""GitHub 로그인과 토큰, 허용 목록 테스트. GitHub 호출은 respx 로 막고 DB 는 대체한다."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth
from app.config import Settings, get_settings

SECRET = "x" * 40


def make_settings(**kw) -> Settings:
    base = dict(
        database_url="postgresql://fake/fake",
        upstage_api_key="fake",
        anthropic_api_key="fake",
        github_client_id="fake-client-id",
        github_client_secret="fake-client-secret",
        jwt_secret=SECRET,
        answer_model="fake",
        embed_passage_model="fake",
        embed_query_model="fake",
    )
    base.update(kw)
    return Settings(_env_file=None, **base)


class FakePool:
    @asynccontextmanager
    async def connection(self):
        yield object()


@pytest.fixture
def settings():
    return make_settings()


@pytest.fixture
def client(settings):
    app = FastAPI()
    app.include_router(auth.router)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[auth.get_pool] = lambda: FakePool()
    return TestClient(app, follow_redirects=False)


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_me_without_token_is_401(client):
    r = client.get("/api/me")
    assert r.status_code == 401
    assert r.json() == {"detail": "로그인이 필요합니다."}


def test_me_with_valid_token(client, settings):
    token = auth.issue_token(auth.User(id=1, login="tester-a"), settings)
    r = client.get("/api/me", headers=bearer(token))
    assert r.status_code == 200
    assert r.json() == {"login": "tester-a"}


def test_expired_token_is_401(client):
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    token = jwt.encode(
        {"sub": "1", "login": "tester-a", "exp": past, "typ": "access"}, SECRET, algorithm="HS256"
    )
    assert client.get("/api/me", headers=bearer(token)).status_code == 401


def test_token_signed_with_other_secret_is_401(client):
    other = make_settings(jwt_secret="y" * 40)
    token = auth.issue_token(auth.User(id=1, login="tester-a"), other)
    assert client.get("/api/me", headers=bearer(token)).status_code == 401


def test_login_redirects_to_github_with_state(client):
    r = client.get("/auth/github/login")
    assert r.status_code == 302
    loc = urlparse(r.headers["location"])
    q = parse_qs(loc.query)
    assert loc.netloc == "github.com"
    assert q["client_id"] == ["fake-client-id"]
    assert q["state"][0]
    assert "scope" not in q


def test_callback_rejects_bad_state(client):
    r = client.get("/auth/github/callback", params={"code": "c", "state": "garbage"})
    assert r.status_code == 400


def test_callback_rejects_access_token_as_state(client, settings):
    token = auth.issue_token(auth.User(id=1, login="tester-a"), settings)
    r = client.get("/auth/github/callback", params={"code": "c", "state": token})
    assert r.status_code == 400


def _mock_github(router: respx.MockRouter, login: str = "tester-a"):
    router.post("https://github.com/login/oauth/access_token").mock(
        return_value=httpx.Response(200, json={"access_token": "gho_fake"})
    )
    router.get("https://api.github.com/user").mock(
        return_value=httpx.Response(200, json={"id": 4242, "login": login})
    )


def _valid_state(client) -> str:
    loc = client.get("/auth/github/login").headers["location"]
    return parse_qs(urlparse(loc).query)["state"][0]


def test_callback_not_allowed_is_403(client, monkeypatch):
    async def deny(conn, login):
        return False

    monkeypatch.setattr(auth, "is_allowed", deny)
    with respx.mock(assert_all_called=False) as router:
        _mock_github(router)
        r = client.get("/auth/github/callback", params={"code": "c", "state": _valid_state(client)})
    assert r.status_code == 403
    assert "허용된 수강생만" in r.text


def test_callback_allowed_returns_postmessage_page(client, monkeypatch, settings):
    async def allow(conn, login):
        return True

    async def save(conn, github_id, login):
        return auth.User(id=7, login=login)

    monkeypatch.setattr(auth, "is_allowed", allow)
    monkeypatch.setattr(auth, "upsert_user", save)
    with respx.mock(assert_all_called=False) as router:
        _mock_github(router)
        r = client.get("/auth/github/callback", params={"code": "c", "state": _valid_state(client)})
    assert r.status_code == 200
    assert "review-auth" in r.text
    assert "window.location.origin" in r.text
    assert '"*"' not in r.text
    # 페이지에 들어간 토큰이 실제로 유효한 접근 토큰이어야 한다
    token = r.text.split('"token": "')[1].split('"')[0]
    assert auth.decode_access_token(token, settings).login == "tester-a"


def test_callback_github_failure_is_502(client):
    with respx.mock(assert_all_called=False) as router:
        router.post("https://github.com/login/oauth/access_token").mock(
            return_value=httpx.Response(200, json={"error": "bad_verification_code"})
        )
        r = client.get("/auth/github/callback", params={"code": "c", "state": _valid_state(client)})
    assert r.status_code == 502
    assert "GitHub 로그인에 실패했습니다" in r.text


@pytest.mark.db
async def test_is_allowed_case_insensitive():
    from app.db.conn import async_pool

    pool = async_pool()
    await pool.open()
    try:
        async with pool.connection() as conn:
            await conn.execute("INSERT INTO allowed_logins (login) VALUES ('tester-a') ON CONFLICT DO NOTHING")
            try:
                assert await auth.is_allowed(conn, "Tester-A") is True
            finally:
                await conn.execute("DELETE FROM allowed_logins WHERE login = 'tester-a'")
    finally:
        await pool.close()
