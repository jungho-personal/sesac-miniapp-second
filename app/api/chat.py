"""대화 목록, 메시지, 질문 스트리밍(SSE)."""

import asyncio
import json
import logging
import uuid
from typing import AsyncIterator, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.auth import User, current_user, get_pool
from app.config import Settings, get_settings
from app.graph.build import stream_answer

log = logging.getLogger("app.chat")
router = APIRouter()

MAX_QUESTION = 2000
STREAM_TIMEOUT = 60
TITLE_LEN = 30
ERROR_MESSAGE = "답변을 만드는 중 문제가 생겼습니다. 잠시 뒤 다시 시도해 주세요."
BAD_QUESTION = "질문은 1자 이상 2,000자 이하로 적어 주세요."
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

    async def questions_today(self, user_id: int) -> int:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT questions FROM usage_daily "
                "WHERE user_id = %s AND day = (now() AT TIME ZONE 'Asia/Seoul')::date",
                (user_id,),
            )
            row = await cur.fetchone()
        return row[0] if row else 0

    async def count_question(self, user_id: int) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO usage_daily (user_id, day, questions) "
                "VALUES (%s, (now() AT TIME ZONE 'Asia/Seoul')::date, 1) "
                "ON CONFLICT (user_id, day) DO UPDATE SET questions = usage_daily.questions + 1",
                (user_id,),
            )

    async def has_lecture_sources(self, thread_id: str) -> bool:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT 1 FROM messages WHERE thread_id = %s AND role = 'assistant' "
                "AND jsonb_array_length(COALESCE(sources->'cited', '[]'::jsonb)) > 0 LIMIT 1",
                (thread_id,),
            )
            return await cur.fetchone() is not None


# ---------- 의존성 (테스트에서 덮어쓴다) ----------


def get_store(pool=Depends(get_pool)) -> ChatStore:
    return ChatStore(pool)


def get_answer_stream(request: Request) -> Callable[[str, str], AsyncIterator[dict]]:
    graph = request.app.state.graph
    return lambda thread_id, question: stream_answer(graph, thread_id, question)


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


@router.get("/api/conversations")
async def list_conversations(user: User = Depends(current_user), store=Depends(get_store)):
    return await store.list_conversations(user.id)


@router.post("/api/conversations")
async def create_conversation(user: User = Depends(current_user), store=Depends(get_store)):
    return {"thread_id": await store.create_conversation(user.id)}


@router.get("/api/conversations/{thread_id}/messages")
async def list_messages(thread_id: str, user: User = Depends(current_user), store=Depends(get_store)):
    await _own_thread(store, user, thread_id)
    return await store.list_messages(thread_id)


@router.post("/api/conversations/{thread_id}/messages")
async def ask(
    thread_id: str,
    body: QuestionBody,
    user: User = Depends(current_user),
    store=Depends(get_store),
    stream=Depends(get_answer_stream),
    settings: Settings = Depends(get_settings),
):
    question = body.content.strip()
    if not question or len(question) > MAX_QUESTION:
        raise HTTPException(status_code=400, detail=BAD_QUESTION)
    await _own_thread(store, user, thread_id)
    if await store.questions_today(user.id) >= settings.daily_question_limit:
        raise HTTPException(status_code=429, detail=LIMIT_REACHED)

    await store.add_message(thread_id, "user", question)
    await store.set_title_if_empty(thread_id, question[:TITLE_LEN])

    async def events():
        try:
            async with asyncio.timeout(STREAM_TIMEOUT):
                async for ev in stream(thread_id, question):
                    kind = ev.get("type")
                    if kind == "route":
                        yield _sse("route", {"route": ev["route"]})
                    elif kind == "token":
                        yield _sse("token", {"text": ev["text"]})
                    elif kind == "reset":
                        yield _sse("reset", {})
                    elif kind == "final":
                        sources = {"cited": ev["cited"], "web": ev["web"]}
                        message_id = await store.add_message(
                            thread_id, "assistant", ev["answer"], sources=sources, route=ev["route"]
                        )
                        await store.touch(thread_id)
                        await store.count_question(user.id)
                        can_quiz = await store.has_lecture_sources(thread_id)
                        yield _sse("sources", sources)
                        yield _sse("done", {"message_id": message_id, "can_quiz": can_quiz})
        except Exception as e:  # 시간 초과 포함. 내용은 남기지 않고 종류만 기록한다
            log.error("답변 스트림 실패: %s", type(e).__name__)
            yield _sse("error", {"message": ERROR_MESSAGE})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
