"""대화 API 와 SSE 스트리밍 테스트. 그래프와 저장소는 가짜로 바꿔 끼운다."""

import json
import re
import uuid

import httpx
import pytest

from app.api.chat import ERROR_MESSAGE, get_answer_stream, get_store
from app.auth import User, current_user
from app.config import Settings, get_settings
from app.main import create_app

SECRET = "x" * 40
ME = User(id=1, login="tester-a")


def make_settings(**kw) -> Settings:
    base = dict(
        database_url="postgresql://fake/fake",
        upstage_api_key="fake",
        anthropic_api_key="fake",
        jwt_secret=SECRET,
        answer_model="fake",
        embed_passage_model="fake",
        embed_query_model="fake",
    )
    base.update(kw)
    return Settings(_env_file=None, **base)


class FakeStore:
    def __init__(self):
        self.convs = {}  # thread_id -> user_id
        self.messages = []  # dict
        self.titles = {}
        self.usage = {}

    async def list_conversations(self, user_id):
        return [
            {"thread_id": t, "title": self.titles.get(t, ""), "updated_at": "2026-12-18T00:00:00+00:00"}
            for t, u in self.convs.items()
            if u == user_id
        ]

    async def create_conversation(self, user_id):
        t = str(uuid.uuid4())
        self.convs[t] = user_id
        return t

    async def owns(self, user_id, thread_id):
        return self.convs.get(thread_id) == user_id

    async def list_messages(self, thread_id):
        return [m for m in self.messages if m["thread_id"] == thread_id]

    async def add_message(self, thread_id, role, content, sources=None, route=None):
        self.messages.append(
            dict(id=len(self.messages) + 1, thread_id=thread_id, role=role, content=content, sources=sources, route=route)
        )
        return len(self.messages)

    async def set_title_if_empty(self, thread_id, title):
        self.titles.setdefault(thread_id, title)

    async def touch(self, thread_id):
        pass

    async def reserve_question(self, user_id, limit):
        if self.usage.get(user_id, 0) >= limit:
            return False
        self.usage[user_id] = self.usage.get(user_id, 0) + 1
        return True

    async def refund_question(self, user_id):
        self.usage[user_id] = max(0, self.usage.get(user_id, 0) - 1)


CITED = [{"n": 1, "chunk_id": 7, "day": 3, "title": "t", "page": 2, "excerpt": "e"}]


class FakeGraph:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def __call__(self, thread_id, question):
        self.calls.append((thread_id, question))
        return self._gen()

    async def _gen(self):
        yield {"type": "route", "route": "lecture_qa"}
        yield {"type": "token", "text": "안녕"}
        if self.fail:
            raise RuntimeError("boom")
        yield {"type": "token", "text": "하세요"}
        yield {"type": "final", "answer": "안녕하세요", "cited": CITED, "web": [], "route": "lecture_qa"}


def build(store, graph, limit=100, user=ME):
    settings = make_settings(daily_question_limit=limit)
    app = create_app(settings, with_lifespan=False)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_answer_stream] = lambda: graph
    if user:
        app.dependency_overrides[current_user] = lambda: user
    return app


def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def parse_sse(text):
    events = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        name, data = None, None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        events.append((name, data))
    return events


async def new_thread(store, user_id=1):
    return await store.create_conversation(user_id)


async def test_healthz_needs_no_token():
    app = build(FakeStore(), FakeGraph(), user=None)
    async with client_for(app) as c:
        r = await c.get("/healthz")
    assert r.status_code == 200 and r.json() == {"ok": True}


async def test_conversations_need_token():
    app = build(FakeStore(), FakeGraph(), user=None)
    async with client_for(app) as c:
        r = await c.get("/api/conversations")
    assert r.status_code == 401


async def test_other_users_thread_is_404():
    store, graph = FakeStore(), FakeGraph()
    other = await store.create_conversation(999)
    async with client_for(build(store, graph)) as c:
        r1 = await c.get(f"/api/conversations/{other}/messages")
        r2 = await c.post(f"/api/conversations/{other}/messages", json={"content": "hi"})
        r3 = await c.get("/api/conversations/not-a-uuid/messages")
    assert r1.status_code == r2.status_code == r3.status_code == 404
    assert graph.calls == []


@pytest.mark.parametrize("content", ["   \n", "가" * 2001])
async def test_invalid_question_is_400(content):
    store, graph = FakeStore(), FakeGraph()
    t = await new_thread(store)
    async with client_for(build(store, graph)) as c:
        r = await c.post(f"/api/conversations/{t}/messages", json={"content": content})
    assert r.status_code == 400
    assert r.json() == {"detail": "질문은 1자 이상 2,000자 이하로 적어 주세요."}
    assert graph.calls == []


async def test_stream_event_order():
    store, graph = FakeStore(), FakeGraph()
    t = await new_thread(store)
    async with client_for(build(store, graph)) as c:
        r = await c.post(f"/api/conversations/{t}/messages", json={"content": "질문"})
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache"
    names = [n for n, _ in parse_sse(r.text)]
    assert names == ["route", "token", "token", "sources", "done"]
    events = dict(parse_sse(r.text))
    assert events["done"] == {"message_id": 2}
    assert events["sources"]["cited"] == CITED


async def test_message_saved_after_done():
    store, graph = FakeStore(), FakeGraph()
    t = await new_thread(store)
    async with client_for(build(store, graph)) as c:
        await c.post(f"/api/conversations/{t}/messages", json={"content": "질문"})
        r = await c.get(f"/api/conversations/{t}/messages")
    assert [m["role"] for m in store.messages] == ["user", "assistant"]
    assert store.messages[1]["sources"] == {"cited": CITED, "web": []}
    assert store.usage[1] == 1 and store.titles[t] == "질문"
    assert r.json()[1]["sources"]["cited"] == CITED


async def test_model_failure_emits_error_event_and_does_not_count():
    store, graph = FakeStore(), FakeGraph(fail=True)
    t = await new_thread(store)
    async with client_for(build(store, graph)) as c:
        r = await c.post(f"/api/conversations/{t}/messages", json={"content": "질문"})
    events = parse_sse(r.text)
    assert events[-1] == ("error", {"message": ERROR_MESSAGE})
    assert ERROR_MESSAGE == "답변을 만드는 중 문제가 생겼습니다. 잠시 뒤 다시 시도해 주세요."
    assert [n for n, _ in events].count("error") == 1
    assert store.usage.get(1, 0) == 0
    assert [m["role"] for m in store.messages] == ["user"]


async def test_daily_limit_is_429():
    store, graph = FakeStore(), FakeGraph()
    t = await new_thread(store)
    async with client_for(build(store, graph, limit=1)) as c:
        first = await c.post(f"/api/conversations/{t}/messages", json={"content": "하나"})
        second = await c.post(f"/api/conversations/{t}/messages", json={"content": "둘"})
    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json() == {"detail": "오늘 질문 횟수를 모두 썼습니다. 내일 다시 이용해 주세요."}
    assert len(graph.calls) == 1


async def test_csp_header_present():
    app = build(FakeStore(), FakeGraph(), user=None)
    async with client_for(app) as c:
        r = await c.get("/healthz")
    assert r.headers["content-security-policy"] == "frame-ancestors 'self'"


async def test_root_serves_html():
    app = build(FakeStore() if "FakeStore" in globals() else None, None, user=None)
    async with client_for(app) as c:
        r = await c.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "GitHub 로 로그인" in r.text


async def test_static_js_served():
    app = build(None, None, user=None)
    async with client_for(app) as c:
        r = await c.get("/static/app.js")
    assert r.status_code == 200 and "review-auth" in r.text


async def test_question_is_counted_when_accepted_not_when_finished():
    """한도는 질문을 받는 순간 차감한다. 답이 끝날 때 세면 동시에 보낸 요청이 모두 통과한다."""
    store = FakeStore()
    t = await new_thread(store)
    seen = []

    async def graph(thread_id, question):
        seen.append(store.usage.get(1, 0))  # 답을 만들기 시작할 때 이미 차감돼 있어야 한다
        yield {"type": "final", "answer": "답", "cited": [], "web": [], "route": "other"}

    async with client_for(build(store, graph, limit=1)) as c:
        r = await c.post(f"/api/conversations/{t}/messages", json={"content": "하나"})
    assert r.status_code == 200 and seen == [1] and store.usage[1] == 1


async def test_docs_are_not_public():
    app = build(FakeStore(), FakeGraph(), user=None)
    async with client_for(app) as c:
        assert (await c.get("/docs")).status_code == 404
        assert (await c.get("/openapi.json")).status_code == 404
        r = await c.get("/healthz")
    assert r.headers["x-content-type-options"] == "nosniff"


async def test_stage_event_is_forwarded():
    store = FakeStore()
    t = await new_thread(store)

    async def graph(thread_id, question):
        yield {"type": "route", "route": "lecture_qa"}
        yield {"type": "stage", "stage": "web"}
        yield {"type": "final", "answer": "답", "cited": [], "web": [], "route": "web"}

    async with client_for(build(store, graph)) as c:
        r = await c.post(f"/api/conversations/{t}/messages", json={"content": "질문"})
    assert ("stage", {"stage": "web"}) in parse_sse(r.text)


async def test_readyz_reports_db_connection_without_details():
    """배포 상태 확인용. DB 에 닿으면 200, 못 닿으면 503. 주소나 오류 내용은 내보내지 않는다."""
    from contextlib import asynccontextmanager

    class Conn:
        async def execute(self, sql):
            return None

    class GoodPool:
        @asynccontextmanager
        async def connection(self, timeout=None):
            yield Conn()

    class BadPool:
        @asynccontextmanager
        async def connection(self, timeout=None):
            raise RuntimeError("postgresql://user:secret@host/db 연결 실패")
            yield

    app = build(FakeStore(), FakeGraph(), user=None)
    async with client_for(app) as c:
        assert (await c.get("/readyz")).status_code == 503  # 풀이 아직 없다
        app.state.pool = GoodPool()
        r = await c.get("/readyz")
        assert r.status_code == 200 and r.json() == {"ok": True}
        app.state.pool = BadPool()
        r = await c.get("/readyz")
        assert r.status_code == 503 and r.json() == {"ok": False} and "secret" not in r.text


# ---------- 연결과 분리된 답 생성 ----------


class SlowGraph:
    """go 를 켤 때까지 첫 글자 뒤에서 멈춰 있는 가짜 그래프."""

    def __init__(self):
        import asyncio

        self.started, self.go = asyncio.Event(), asyncio.Event()

    async def __call__(self, thread_id, question):
        yield {"type": "token", "text": "안녕"}
        self.started.set()
        await self.go.wait()
        yield {"type": "final", "answer": "안녕하세요", "cited": CITED, "web": [], "route": "lecture_qa"}


async def test_answer_survives_disconnect_and_can_be_followed_again():
    import asyncio

    store, graph = FakeStore(), SlowGraph()
    t = await new_thread(store)
    url = f"/api/conversations/{t}"
    app = build(store, graph)
    async with asyncio.timeout(10), client_for(app) as c:
        first = asyncio.create_task(c.post(f"{url}/messages", json={"content": "질문"}))
        await graph.started.wait()
        first.cancel()  # 새로고침이나 탭 닫기
        await asyncio.gather(first, return_exceptions=True)
        busy = await c.post(f"{url}/messages", json={"content": "또"})
        assert busy.status_code == 409 and store.usage[1] == 1
        again = asyncio.create_task(c.get(f"{url}/stream"))
        await asyncio.sleep(0.05)
        graph.go.set()
        names = [n for n, _ in parse_sse((await again).text)]
        assert names == ["token", "sources", "done"]  # 처음부터 다시 받는다
        assert (await c.get(f"{url}/stream")).status_code == 204
    assert [m["role"] for m in store.messages] == ["user", "assistant"]


async def test_stream_of_other_user_is_404():
    store = FakeStore()
    t = await store.create_conversation(999)
    async with client_for(build(store, FakeGraph())) as c:
        assert (await c.get(f"/api/conversations/{t}/stream")).status_code == 404


async def test_limit_rejection_frees_the_conversation():
    store = FakeStore()
    t = await new_thread(store)
    app = build(store, FakeGraph(), limit=0)
    async with client_for(app) as c:
        for _ in range(2):  # 두 번째도 409 가 아니라 429
            assert (await c.post(f"/api/conversations/{t}/messages", json={"content": "하나"})).status_code == 429


async def test_shutdown_refunds_unfinished_answer():
    import asyncio

    store, graph = FakeStore(), SlowGraph()
    t = await new_thread(store)
    app = build(store, graph)
    async with asyncio.timeout(10), client_for(app) as c:
        req = asyncio.create_task(c.post(f"/api/conversations/{t}/messages", json={"content": "질문"}))
        await graph.started.wait()
        await app.state.answer_jobs.close()
        events = parse_sse((await req).text)
    assert events[-1][0] == "error" and store.usage[1] == 0


async def test_notices_tab_is_served():
    async with client_for(build(None, None, user=None)) as c:
        r = await c.get("/")
    panel = r.text.split('id="notices-panel"')[1].split('id="admin-panel"')[0]
    dates = re.findall(r'datetime="([\d-]+)"', panel)
    assert dates == sorted(dates, reverse=True) and len(dates) == panel.count("<details")  # 최신이 맨 위
    assert "<details open" not in panel  # 여는 것은 app.js 가 맨 위 하나만 한다
    assert "문제 풀기" in panel and "관리자" not in panel and "가입자" not in panel
