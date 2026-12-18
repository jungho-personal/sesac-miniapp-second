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
GITHUB_ID = 4242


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


@pytest.fixture(autouse=True)
def _active(monkeypatch):
    # 토큰 확인 때의 "아직 허용된 사용자인가" 검사는 DB 를 쓰므로 기본으로 통과시킨다
    async def yes(request, user):
        return True

    monkeypatch.setattr(auth, "still_allowed", yes)
    auth._attempts.clear()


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
    assert r.json() == {"login": "tester-a", "is_admin": False}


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
    async def deny(conn, login, github_id):
        return "unknown"

    monkeypatch.setattr(auth, "login_status", deny)
    with respx.mock(assert_all_called=False) as router:
        _mock_github(router)
        r = client.get("/auth/github/callback", params={"code": "c", "state": _valid_state(client)})
    assert r.status_code == 403
    assert "허용된 수강생만" in r.text


def test_callback_allowed_returns_postmessage_page(client, monkeypatch, settings):
    async def allow(conn, login, github_id):
        return "allowed"

    async def save(conn, github_id, login):
        return auth.User(id=7, login=login)

    monkeypatch.setattr(auth, "login_status", allow)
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
async def _db():
    from app.db.conn import async_pool

    pool = async_pool(max_size=1)
    await pool.open()
    return pool


@pytest.mark.db
async def test_login_status_binds_github_id_and_survives_rename():
    """허용·차단은 바뀌지 않는 GitHub 번호에 묶인다. 아이디를 바꿔도 따라간다."""
    pool = await _db()
    try:
        async with pool.connection() as conn:
            await conn.execute("DELETE FROM allowed_logins WHERE login LIKE 'zz-id-%'")
            await conn.execute("INSERT INTO allowed_logins (login) VALUES ('zz-id-a')")
            try:
                assert await auth.login_status(conn, "ZZ-ID-A", -501) == "allowed"  # 직접 추가한 줄에 번호가 묶인다
                assert await auth.login_status(conn, "zz-id-a", -502) == "taken"  # 같은 이름의 다른 사람
                assert await auth.login_status(conn, "zz-id-renamed", -501) == "allowed"  # 이름을 바꾼 본인
                await auth.set_blocked(conn, "zz-id-renamed", True)
                assert await auth.login_status(conn, "zz-id-again", -501) == "blocked"  # 차단 뒤 이름을 또 바꿈
                assert await auth.login_status(conn, "zz-id-new", -503) == "unknown"
                await auth.add_allowed(conn, "zz-id-new", "invite", -503)
                assert await auth.login_status(conn, "zz-id-new", -503) == "allowed"
            finally:
                await conn.execute("DELETE FROM allowed_logins WHERE login LIKE 'zz-id-%'")
    finally:
        await pool.close()


# ---------- 초대 코드 ----------

CODE = "class-code-1234"


@pytest.fixture
def invite_client():
    s = make_settings(invite_code=CODE, admin_logins="Boss-A, other")
    app = FastAPI()
    app.include_router(auth.router)
    app.dependency_overrides[get_settings] = lambda: s
    app.dependency_overrides[auth.get_pool] = lambda: FakePool()
    return TestClient(app, follow_redirects=False), s


def _status(monkeypatch, value):
    async def status(conn, login, github_id):
        return value

    monkeypatch.setattr(auth, "login_status", status)


def _callback(c):
    state = parse_qs(urlparse(c.get("/auth/github/login").headers["location"]).query)["state"][0]
    with respx.mock(assert_all_called=False) as router:
        _mock_github(router, "Tester-A")
        return c.get("/auth/github/callback", params={"code": "c", "state": state})


def _ticket(page: str) -> str:
    return page.split('name="ticket" value="')[1].split('"')[0]


def _post(c, ticket, code):
    return c.post("/auth/invite", data={"ticket": ticket, "code": code})


def test_unknown_login_gets_invite_form_when_code_is_set(invite_client, monkeypatch):
    c, _ = invite_client
    _status(monkeypatch, "unknown")
    r = _callback(c)
    assert r.status_code == 200
    assert 'action="/auth/invite"' in r.text and "review-auth" not in r.text
    assert CODE not in r.text


def test_right_code_registers_and_logs_in(invite_client, monkeypatch):
    c, s = invite_client
    _status(monkeypatch, "unknown")
    added = []

    async def add(conn, login, via, github_id):
        added.append((login, via, github_id))

    async def save(conn, github_id, login):
        return auth.User(id=9, login=login)

    monkeypatch.setattr(auth, "add_allowed", add)
    monkeypatch.setattr(auth, "upsert_user", save)
    r = _post(c, _ticket(_callback(c).text), f"  {CODE} ")
    assert r.status_code == 200 and "review-auth" in r.text
    assert added == [("tester-a", "invite", GITHUB_ID)]
    token = r.text.split('"token": "')[1].split('"')[0]
    assert auth.decode_access_token(token, s).login == "Tester-A"


def test_wrong_code_is_403_and_not_registered(invite_client, monkeypatch):
    c, _ = invite_client
    _status(monkeypatch, "unknown")
    added = []

    async def add(conn, login, via, github_id):
        added.append(login)

    monkeypatch.setattr(auth, "add_allowed", add)
    r = _post(c, _ticket(_callback(c).text), "wrong")
    assert r.status_code == 403 and "review-auth" not in r.text and added == []
    assert 'action="/auth/invite"' in r.text  # 다시 입력할 수 있다


def test_blocked_login_cannot_use_invite_code(invite_client, monkeypatch):
    c, _ = invite_client
    _status(monkeypatch, "unknown")
    ticket = _ticket(_callback(c).text)
    _status(monkeypatch, "blocked")
    r = _callback(c)
    assert r.status_code == 403 and 'action="/auth/invite"' not in r.text
    assert _post(c, ticket, CODE).status_code == 403


def test_invite_rejects_bad_ticket(invite_client):
    c, s = invite_client
    assert _post(c, "not-a-ticket", CODE).status_code == 400
    assert _post(c, auth.issue_token(auth.User(id=1, login="x"), s), CODE).status_code == 400


def test_too_many_wrong_codes_is_429(invite_client, monkeypatch):
    c, _ = invite_client
    _status(monkeypatch, "unknown")
    ticket = _ticket(_callback(c).text)
    for _ in range(auth.MAX_INVITE_ATTEMPTS):
        assert _post(c, ticket, "wrong").status_code == 403
    assert _post(c, ticket, CODE).status_code == 429


def test_no_invite_form_when_code_not_set(client, monkeypatch):
    _status(monkeypatch, "unknown")
    r = _callback(client)
    assert r.status_code == 403 and "/auth/invite" not in r.text
    assert client.post("/auth/invite", data={"ticket": "t", "code": ""}).status_code == 404


def test_token_of_removed_user_is_401(client, settings, monkeypatch):
    async def no(request, user):
        return False

    monkeypatch.setattr(auth, "still_allowed", no)
    token = auth.issue_token(auth.User(id=1, login="tester-a"), settings)
    assert client.get("/api/me", headers=bearer(token)).status_code == 401


def test_me_reports_admin(invite_client):
    c, s = invite_client
    admin = auth.issue_token(auth.User(id=1, login="boss-a"), s)
    other = auth.issue_token(auth.User(id=2, login="tester-a"), s)
    assert c.get("/api/me", headers=bearer(admin)).json() == {"login": "boss-a", "is_admin": True}
    assert c.get("/api/me", headers=bearer(other)).json()["is_admin"] is False


def test_attempts_are_recorded_before_any_wait():
    """시도는 DB 를 기다리기 전에 바로 기록한다. 그래야 동시에 보낸 요청도 한도에 걸린다."""
    auth._attempts.clear()
    results = [auth.register_attempt(77) for _ in range(auth.MAX_INVITE_ATTEMPTS + 3)]
    assert results == [True] * auth.MAX_INVITE_ATTEMPTS + [False] * 3
    assert auth.register_attempt(78) is True  # 다른 사람은 따로 센다


def test_short_invite_code_is_rejected_without_echoing_it():
    with pytest.raises(Exception) as e:
        make_settings(invite_code="short-1")
    assert "short-1" not in str(e.value)
    assert make_settings(invite_code="").invite_code == ""  # 비우면 기능을 끈다


def test_bad_secret_is_not_echoed_in_error():
    with pytest.raises(Exception) as e:
        make_settings(jwt_secret="too-short-secret")
    assert "too-short-secret" not in str(e.value)
