"""대화 목록, 메시지, 질문 스트리밍(SSE)."""

import asyncio
import json
import logging
import uuid
from typing import AsyncIterator, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from app.answers import AnswerJob, AnswerJobs
from app.auth import User, current_user, get_pool
from app.config import Settings, get_settings
from app.api import usage
from app.graph.build import stream_answer
from app.graph.nodes import clean_excerpt

log = logging.getLogger("app.chat")
router = APIRouter()

MAX_QUESTION = 2000
STREAM_TIMEOUT = 120  # 가장 긴 경로(검색 → 답 → 근거 검증 → 다시 쓰기 → 웹 보완 45초)가 들어가야 한다
TITLE_LEN = 30
ERROR_MESSAGE = "답변을 만드는 중 문제가 생겼습니다. 잠시 뒤 다시 시도해 주세요."
BAD_QUESTION = "질문은 1자 이상 2,000자 이하로 적어 주세요."
ALREADY_ANSWERING = "이 대화에서 답을 만드는 중입니다. 끝난 뒤에 질문해 주세요."
LIMIT_REACHED = "오늘 질문 횟수를 모두 썼습니다. 내일 다시 이용해 주세요."


class ChatStore:
    """대화 관련 DB 접근을 모아 둔다(테스트에서는 같은 메서드를 가진 가짜로 바꾼다)."""

    def __init__(self, pool):
        self.pool = pool

    async def list_conversations(self, user_id: int) -> list[dict]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                # 질문이 한 번도 없는 대화는 목록에 내지 않는다
                "SELECT c.thread_id, c.title, c.updated_at FROM conversations c "
                "WHERE c.user_id = %s AND EXISTS (SELECT 1 FROM messages m WHERE m.thread_id = c.thread_id) "
                "ORDER BY c.updated_at DESC",
                (user_id,),
            )
            rows = await cur.fetchall()
        return [{"thread_id": str(r[0]), "title": r[1], "updated_at": r[2].isoformat()} for r in rows]

    async def create_conversation(self, user_id: int) -> str:
        thread_id = str(uuid.uuid4())
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO conversations (thread_id, user_id) VALUES (%s, %s)", (thread_id, user_id)
            )
        return thread_id

    async def owns(self, user_id: int, thread_id: str) -> bool:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT 1 FROM conversations WHERE thread_id = %s AND user_id = %s", (thread_id, user_id)
            )
            return await cur.fetchone() is not None

    async def list_messages(self, thread_id: str) -> list[dict]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT role, content, sources, route FROM messages WHERE thread_id = %s ORDER BY id",
                (thread_id,),
            )
            rows = await cur.fetchall()
        return [{"role": r[0], "content": r[1], "sources": r[2], "route": r[3]} for r in rows]

    async def add_message(self, thread_id, role, content, sources=None, route=None) -> int:
        from psycopg.types.json import Jsonb

        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO messages (thread_id, role, content, sources, route) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (thread_id, role, content, Jsonb(sources) if sources is not None else None, route),
            )
            return (await cur.fetchone())[0]

    async def set_title_if_empty(self, thread_id: str, title: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE conversations SET title = %s WHERE thread_id = %s AND title = ''", (title, thread_id)
            )

    async def touch(self, thread_id: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE conversations SET updated_at = now() WHERE thread_id = %s", (thread_id,))

    async def reserve_question(self, user_id: int, limit: int) -> bool:
        return await usage.reserve(self.pool, user_id, limit)

    async def refund_question(self, user_id: int) -> None:
        await usage.refund(self.pool, user_id)


# ---------- 의존성 (테스트에서 덮어쓴다) ----------


def get_store(pool=Depends(get_pool)) -> ChatStore:
    return ChatStore(pool)


def get_answer_stream(request: Request) -> Callable[[str, str], AsyncIterator[dict]]:
    graph = request.app.state.graph
    return lambda thread_id, question: stream_answer(graph, thread_id, question)


def get_answer_jobs(request: Request) -> AnswerJobs:
    return request.app.state.answer_jobs


# ---------- 라우트 ----------


class QuestionBody(BaseModel):
    content: str


def _sse(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _check_thread_id(thread_id: str) -> None:
    try:
        uuid.UUID(thread_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="대화를 찾을 수 없습니다.") from None


async def _own_thread(store, user: User, thread_id: str) -> None:
    _check_thread_id(thread_id)
    if not await store.owns(user.id, thread_id):
        raise HTTPException(status_code=404, detail="대화를 찾을 수 없습니다.")


@router.get("/healthz")
def healthz():
    return {"ok": True}


@router.get("/readyz")
async def readyz(request: Request):
    """DB 까지 닿는지 본다. 배포 때 이 주소가 200 이어야 새 버전으로 바뀐다."""
    pool = getattr(request.app.state, "pool", None)
    try:
        if pool is None:
            raise RuntimeError("no pool")
        async with pool.connection(timeout=5) as conn:
            await conn.execute("SELECT 1")
    except Exception as e:
        log.error("DB 확인 실패: %s", type(e).__name__)
        return JSONResponse({"ok": False}, status_code=503)
    return {"ok": True}


@router.get("/api/conversations")
async def list_conversations(user: User = Depends(current_user), store=Depends(get_store)):
    return await store.list_conversations(user.id)


@router.post("/api/conversations")
async def create_conversation(user: User = Depends(current_user), store=Depends(get_store)):
    return {"thread_id": await store.create_conversation(user.id)}


@router.get("/api/conversations/{thread_id}/messages")
async def list_messages(thread_id: str, user: User = Depends(current_user), store=Depends(get_store)):
    await _own_thread(store, user, thread_id)
    messages = await store.list_messages(thread_id)
    # 예전에 저장된 발췌에도 같은 정리를 적용한다(이미 정리된 글은 그대로 나온다)
    for m in messages:
        for c in (m.get("sources") or {}).get("cited") or []:
            c["excerpt"] = clean_excerpt(c.get("excerpt") or "")
    return messages


@router.post("/api/conversations/{thread_id}/messages")
async def ask(
    thread_id: str,
    body: QuestionBody,
    user: User = Depends(current_user),
    store=Depends(get_store),
    stream=Depends(get_answer_stream),
    jobs: AnswerJobs = Depends(get_answer_jobs),
    settings: Settings = Depends(get_settings),
):
    question = body.content.strip()
    if not question or len(question) > MAX_QUESTION:
        raise HTTPException(status_code=400, detail=BAD_QUESTION)
    await _own_thread(store, user, thread_id)
    thread_id = _job_key(thread_id)
    job = jobs.claim(thread_id)
    if job is None:
        raise HTTPException(status_code=409, detail=ALREADY_ANSWERING)
    reserved = False
    try:
        # 받는 순간 차감한다. 답을 만들지 못하면 되돌린다.
        reserved = await store.reserve_question(user.id, settings.daily_question_limit)
        if not reserved:
            raise HTTPException(status_code=429, detail=LIMIT_REACHED)
        await store.add_message(thread_id, "user", question)
        await store.set_title_if_empty(thread_id, question[:TITLE_LEN])
    except BaseException:
        job.finish()
        if reserved:
            await _refund(store, user.id)
        raise
    job.start(_answer_events(store, stream, user.id, thread_id, question))
    return _sse_response(job)


@router.get("/api/conversations/{thread_id}/stream")
async def follow_answer(
    thread_id: str,
    user: User = Depends(current_user),
    store=Depends(get_store),
    jobs: AnswerJobs = Depends(get_answer_jobs),
):
    """만드는 중인 답을 처음부터 이어 받는다. 만드는 답이 없으면 204."""
    await _own_thread(store, user, thread_id)
    job = jobs.get(_job_key(thread_id))
    return _sse_response(job) if job else Response(status_code=204)


def _job_key(thread_id: str) -> str:
    """같은 대화를 다르게 적은 주소(대문자 등)도 한 작업으로 센다."""
    return str(uuid.UUID(thread_id))


def _sse_response(job: AnswerJob) -> StreamingResponse:
    return StreamingResponse(
        job.follow(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _refund(store, user_id: int) -> None:
    try:
        await store.refund_question(user_id)
    except Exception as e:
        log.error("횟수 되돌리기 실패: %s", type(e).__name__)


async def _answer_events(store, stream, user_id: int, thread_id: str, question: str) -> AsyncIterator[str]:
    """답을 만들어 저장하면서 화면에 보낼 이벤트를 낸다."""
    done = False
    try:
        async with asyncio.timeout(STREAM_TIMEOUT):
            async for ev in stream(thread_id, question):
                kind = ev.get("type")
                if kind == "route":
                    yield _sse("route", {"route": ev["route"]})
                elif kind == "token":
                    yield _sse("token", {"text": ev["text"]})
                elif kind == "stage":
                    yield _sse("stage", {"stage": ev["stage"]})
                elif kind == "reset":
                    yield _sse("reset", {})
                elif kind == "final":
                    sources = {"cited": ev["cited"], "web": ev["web"]}
                    message_id = await store.add_message(
                        thread_id, "assistant", ev["answer"], sources=sources, route=ev["route"]
                    )
                    done = True
                    await store.touch(thread_id)
                    yield _sse("sources", sources)
                    yield _sse("done", {"message_id": message_id})
    except (Exception, asyncio.CancelledError) as e:  # 시간 초과와 서버 종료 포함. 종류만 기록한다
        log.error("답변 스트림 실패: %s", type(e).__name__)
        if not done:
            await _refund(store, user_id)  # 실패한 질문은 횟수에서 뺀다
        yield _sse("error", {"message": ERROR_MESSAGE})
