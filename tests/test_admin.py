"""관리자용 가입자 목록과 차단 API 테스트. DB 함수는 바꿔 끼운다."""

from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth
from app.api import admin
from app.config import get_settings
from tests.test_auth import make_settings


class FakePool:
    @asynccontextmanager
    async def connection(self):
        yield object()


@pytest.fixture
def setup(monkeypatch):
    s = make_settings(admin_logins="boss-a")
    app = FastAPI()
    app.include_router(admin.router)
    app.dependency_overrides[get_settings] = lambda: s
    app.dependency_overrides[auth.get_pool] = lambda: FakePool()
    calls = []

    async def members(conn):
        return [{"login": "tester-a", "blocked": False, "via": "invite", "created_at": "2026-12-18T00:00:00+00:00"}]

    async def stats(conn, login):
        return {"login": login, "conversations": 2} if login == "tester-a" else None

    async def set_blocked(conn, login, blocked):
        calls.append((login, blocked))
        return login != "nobody"

    async def yes(request, user):
        return True

    monkeypatch.setattr(auth, "list_members", members)
    monkeypatch.setattr(auth, "member_stats", stats)
    monkeypatch.setattr(auth, "set_blocked", set_blocked)
    monkeypatch.setattr(auth, "still_allowed", yes)

    def headers(login):
        return {"Authorization": "Bearer " + auth.issue_token(auth.User(id=1, login=login), s)}

    return TestClient(app), headers, calls


def test_members_requires_admin(setup):
    c, h, _ = setup
    assert c.get("/api/admin/members").status_code == 401
    assert c.get("/api/admin/members", headers=h("tester-a")).status_code == 403
    assert c.post("/api/admin/members/tester-a/block", headers=h("tester-a")).status_code == 403


def test_admin_lists_members(setup):
    c, h, _ = setup
    r = c.get("/api/admin/members", headers=h("Boss-A"))
    assert r.status_code == 200 and r.json()[0]["login"] == "tester-a"


def test_block_and_unblock(setup):
    c, h, calls = setup
    auth._allowed_cache[7] = (10**12, True)
    r = c.post("/api/admin/members/Tester-A/block", headers=h("boss-a"))
    assert r.json() == {"login": "tester-a", "blocked": True}
    assert auth._allowed_cache == {}  # 차단은 바로 적용된다
    assert c.post("/api/admin/members/tester-a/unblock", headers=h("boss-a")).json()["blocked"] is False
    assert calls == [("tester-a", True), ("tester-a", False)]


def test_block_unknown_login_is_404(setup):
    c, h, _ = setup
    assert c.post("/api/admin/members/nobody/block", headers=h("boss-a")).status_code == 404


def test_admin_cannot_block_self(setup):
    c, h, calls = setup
    assert c.post("/api/admin/members/boss-a/block", headers=h("boss-a")).status_code == 400
    assert calls == []


def test_member_stats_is_admin_only(setup):
    c, h, _ = setup
    url = "/api/admin/members/Tester-A/stats"
    assert c.get(url).status_code == 401
    assert c.get(url, headers=h("tester-a")).status_code == 403
    assert c.get(url, headers=h("boss-a")).json() == {"login": "tester-a", "conversations": 2}
    assert c.get("/api/admin/members/nobody/stats", headers=h("boss-a")).status_code == 404
