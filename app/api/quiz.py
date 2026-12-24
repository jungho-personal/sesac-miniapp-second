"""대화 직후 퀴즈: 만들기, 제출(채점), 기록."""

import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api import usage
from app.api.chat import LIMIT_REACHED, _check_thread_id
from app.auth import User, current_user, get_pool
from app.config import Settings, get_settings
from app.models import get_models
from app.quiz.service import QuizItem, generate_quiz, grade

log = logging.getLogger("app.quiz")
router = APIRouter()

NO_SOURCES = "강의자료를 근거로 한 답이 있어야 문제를 만들 수 있습니다."
NEED_NEW_ANSWER = "새로 질문한 뒤에 다시 문제를 풀 수 있습니다."
ALREADY_MAKING = "이 대화의 문제를 만드는 중입니다. 잠시만 기다려 주세요."
GENERATE_FAILED = "문제를 만들지 못했습니다. 다시 시도해 주세요."
ALREADY_SUBMITTED = "이미 제출한 퀴즈입니다."
NOT_FOUND = "퀴즈를 찾을 수 없습니다."
MAX_CHUNKS = 8
QUESTIONS = 3
MAX_ANSWER = 200  # 단답은 이 길이까지만 채점 모델에 보낸다


class QuizStore:
    """퀴즈 관련 DB 접근(테스트에서는 같은 메서드를 가진 가짜로 바꾼다)."""

    def __init__(self, pool):
        self.pool = pool

    async def reserve_question(self, user_id: int, limit: int) -> bool:
        return await usage.reserve(self.pool, user_id, limit)

    async def refund_question(self, user_id: int) -> None:
        await usage.refund(self.pool, user_id)

    async def owns_thread(self, user_id: int, thread_id: str) -> bool:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT 1 FROM conversations WHERE thread_id = %s AND user_id = %s", (thread_id, user_id)
            )
            return await cur.fetchone() is not None

    async def quiz_state(self, thread_id: str) -> dict:
        """마지막 퀴즈와, 그 뒤에 강의 근거가 있는 답이 새로 생겼는지."""
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "WITH last AS (SELECT id, score, created_at FROM quizzes WHERE thread_id = %(t)s "
                "              ORDER BY created_at DESC, id DESC LIMIT 1), "
                "ans AS (SELECT max(created_at) AS at FROM messages WHERE thread_id = %(t)s AND role = 'assistant' "
                "        AND jsonb_array_length(COALESCE(sources->'cited', '[]'::jsonb)) > 0) "
                "SELECT last.id, last.score, ans.at IS NOT NULL, "
                "       COALESCE(ans.at > COALESCE(last.created_at, '-infinity'), false), now() "
                "FROM ans LEFT JOIN last ON true",
                {"t": thread_id},
            )
            r = await cur.fetchone()
        return {"quiz_id": r[0], "score": r[1], "has_sources": r[2], "fresh": r[3], "now": r[4]}

    async def recent_chunks(self, thread_id: str, limit: int = MAX_CHUNKS) -> list[dict]:
        """답 메시지에 인용된 청크 본문을 최근 것부터 가져온다."""
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT c.id, c.day, d.title, c.page, c.content FROM ("
                "  SELECT (e->>'chunk_id')::int AS cid, max(m.id) AS mid "
                "  FROM messages m, jsonb_array_elements(COALESCE(m.sources->'cited', '[]'::jsonb)) e "
                "  WHERE m.thread_id = %s AND m.role = 'assistant' "
                "  GROUP BY 1 ORDER BY mid DESC LIMIT %s"
                ") r JOIN chunks c ON c.id = r.cid JOIN documents d ON d.id = c.document_id "
                "ORDER BY r.mid DESC",
                (thread_id, limit),
            )
            rows = await cur.fetchall()
        return [{"chunk_id": r[0], "day": r[1], "title": r[2], "page": r[3], "content": r[4]} for r in rows]

    async def create_quiz(
        self, user_id: int, thread_id: str, items: list[QuizItem], created_at: datetime
    ) -> tuple[int, list[dict]]:
        from psycopg.types.json import Jsonb

        # 퀴즈와 문항을 한 묶음으로 넣는다. 도중에 실패하면 반쪽짜리 퀴즈가 남지 않는다.
        async with self.pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "INSERT INTO quizzes (user_id, thread_id, created_at) VALUES (%s, %s, %s) RETURNING id",
                (user_id, thread_id, created_at),
            )
            quiz_id = (await cur.fetchone())[0]
            for seq, it in enumerate(items, 1):
                await conn.execute(
                    "INSERT INTO quiz_questions (quiz_id, seq, kind, question, choices, answer, explanation, source_chunk_id) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (quiz_id, seq, it.kind, it.question, Jsonb(it.choices), it.answer, it.explanation, it.source_chunk_id),
                )
            questions = await self._questions(conn, quiz_id)
        return quiz_id, questions

    async def _questions(self, conn, quiz_id: int) -> list[dict]:
        cur = await conn.execute(
            "SELECT q.id, q.seq, q.kind, q.question, q.choices, q.answer, q.explanation, c.day, d.title, c.page, "
            "q.user_answer, q.is_correct "
            "FROM quiz_questions q LEFT JOIN chunks c ON c.id = q.source_chunk_id "
            "LEFT JOIN documents d ON d.id = c.document_id WHERE q.quiz_id = %s ORDER BY q.seq",
            (quiz_id,),
        )
        return [
            {
                "id": r[0], "seq": r[1], "kind": r[2], "question": r[3], "choices": r[4] or [],
                "answer": r[5], "explanation": r[6], "source": {"day": r[7], "title": r[8], "page": r[9]},
                "user_answer": r[10], "is_correct": r[11],
            }
            for r in await cur.fetchall()
        ]

    async def get_quiz(self, user_id: int, quiz_id: int) -> dict | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT thread_id, score FROM quizzes WHERE id = %s AND user_id = %s", (quiz_id, user_id)
            )
            row = await cur.fetchone()
            if row is None:
                return None
            return {"thread_id": str(row[0]), "score": row[1], "questions": await self._questions(conn, quiz_id)}

    async def save_result(self, quiz_id: int, graded: list[tuple[int, str, bool]], score: int) -> bool:
        """채점 결과를 저장한다. 이미 제출됐으면 False."""
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE quizzes SET score = %s WHERE id = %s AND score IS NULL RETURNING id", (score, quiz_id)
            )
            if await cur.fetchone() is None:
                return False
            for qid, answer, ok in graded:
                await conn.execute(
                    "UPDATE quiz_questions SET user_answer = %s, is_correct = %s WHERE id = %s AND quiz_id = %s",
                    (answer, ok, qid, quiz_id),
                )
        return True

    async def list_quizzes(self, user_id: int) -> list[dict]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT z.id, z.thread_id, COALESCE(cv.title, ''), z.created_at, z.score, "
                "(SELECT count(*) FROM quiz_questions q WHERE q.quiz_id = z.id) "
                "FROM quizzes z LEFT JOIN conversations cv ON cv.thread_id = z.thread_id "
                "WHERE z.user_id = %s ORDER BY z.created_at DESC, z.id DESC",
                (user_id,),
            )
            rows = await cur.fetchall()
        return [
            {"quiz_id": r[0], "thread_id": str(r[1]), "title": r[2], "created_at": r[3].isoformat(),
             "score": r[4], "total": r[5]}
            for r in rows
        ]


def get_quiz_store(pool=Depends(get_pool)) -> QuizStore:
    return QuizStore(pool)


class SubmitBody(BaseModel):
    answers: dict[str, str] = {}


def get_quiz_making(request: Request) -> set[str]:
    return request.app.state.quiz_making


async def _own_thread(store, user: User, thread_id: str) -> str:
    _check_thread_id(thread_id)
    if not await store.owns_thread(user.id, thread_id):
        raise HTTPException(status_code=404, detail="대화를 찾을 수 없습니다.")
    return str(uuid.UUID(thread_id))


def _to_solve(quiz_id: int, questions: list[dict]) -> dict:
    """풀 문제. 정답과 해설은 빼고 보낸다."""
    return {
        "quiz_id": quiz_id,
        "questions": [{k: q[k] for k in ("id", "seq", "kind", "question", "choices")} for q in questions],
    }


async def _open_quiz(store, user: User, state: dict) -> dict | None:
    """마지막 퀴즈가 아직 제출 전이면 그 문제."""
    if state["quiz_id"] is None or state["score"] is not None:
        return None
    quiz = await store.get_quiz(user.id, state["quiz_id"])
    return _to_solve(state["quiz_id"], quiz["questions"]) if quiz else None


@router.get("/api/conversations/{thread_id}/quiz")
async def quiz_status(
    thread_id: str,
    user: User = Depends(current_user),
    store=Depends(get_quiz_store),
    making: set[str] = Depends(get_quiz_making),
):
    """이 대화에서 지금 문제를 풀 수 있는지. 화면의 버튼은 이 값만 따른다."""
    thread_id = await _own_thread(store, user, thread_id)
    busy = thread_id in making
    state = await store.quiz_state(thread_id)
    open_quiz = await _open_quiz(store, user, state)
    return {
        "making": busy,
        "can_quiz": state["fresh"] and open_quiz is None and not busy,
        "quizzed": state["quiz_id"] is not None and open_quiz is None,
        "open_quiz": open_quiz,
    }


@router.post("/api/conversations/{thread_id}/quiz")
async def make_quiz(
    thread_id: str,
    user: User = Depends(current_user),
    store=Depends(get_quiz_store),
    models=Depends(get_models),
    settings: Settings = Depends(get_settings),
    making: set[str] = Depends(get_quiz_making),
):
    thread_id = await _own_thread(store, user, thread_id)
    if thread_id in making:  # 검사와 등록 사이에 기다림(await)이 없어야 한다
        raise HTTPException(status_code=409, detail=ALREADY_MAKING)
    making.add(thread_id)
    try:
        state = await store.quiz_state(thread_id)
        open_quiz = await _open_quiz(store, user, state)
        if open_quiz:
            return open_quiz  # 풀던 문제를 이어서 푼다. 새로 만들지 않으므로 횟수도 세지 않는다
        if not state["has_sources"]:
            raise HTTPException(status_code=409, detail=NO_SOURCES)
        if not state["fresh"]:
            raise HTTPException(status_code=409, detail=NEED_NEW_ANSWER)
        # 퀴즈 만들기도 모델을 부르므로 질문과 같은 하루 한도에서 센다
        if not await store.reserve_question(user.id, settings.daily_question_limit):
            raise HTTPException(status_code=429, detail=LIMIT_REACHED)
        chunks = await store.recent_chunks(thread_id, MAX_CHUNKS)
        try:
            items = await generate_quiz(chunks, models, QUESTIONS)
        except Exception as e:
            log.error("퀴즈 만들기 실패: %s", type(e).__name__)
            items = []
        if not items:
            await store.refund_question(user.id)
            raise HTTPException(status_code=502, detail=GENERATE_FAILED)
        # 만들기 시작한 시각으로 저장한다. 만드는 동안 끝난 답은 다음 퀴즈의 새 답이 된다
        quiz_id, questions = await store.create_quiz(user.id, thread_id, items, state["now"])
        return _to_solve(quiz_id, questions)
    finally:
        making.discard(thread_id)


@router.post("/api/quizzes/{quiz_id}/submit")
async def submit_quiz(
    quiz_id: int,
    body: SubmitBody,
    user: User = Depends(current_user),
    store=Depends(get_quiz_store),
    models=Depends(get_models),
):
    quiz = await store.get_quiz(user.id, quiz_id)
    if quiz is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    if quiz["score"] is not None:
        raise HTTPException(status_code=409, detail=ALREADY_SUBMITTED)

    results, graded = [], []
    for q in quiz["questions"]:
        given = body.answers.get(str(q["id"]), "")[:MAX_ANSWER]
        item = QuizItem.model_construct(
            kind=q["kind"], question=q["question"], choices=q["choices"], answer=q["answer"],
            explanation=q["explanation"], source_chunk_id=0,
        )
        ok = await grade(item, given, models)
        graded.append((q["id"], given, ok))
        results.append(
            {"id": q["id"], "is_correct": ok, "answer": q["answer"], "explanation": q["explanation"],
             "source": q["source"]}
        )
    score = sum(1 for _, _, ok in graded if ok)
    if not await store.save_result(quiz_id, graded, score):
        raise HTTPException(status_code=409, detail=ALREADY_SUBMITTED)
    return {"score": score, "total": len(results), "results": results}


@router.get("/api/quizzes")
async def list_quizzes(user: User = Depends(current_user), store=Depends(get_quiz_store)):
    return await store.list_quizzes(user.id)


@router.get("/api/quizzes/{quiz_id}")
async def quiz_detail(quiz_id: int, user: User = Depends(current_user), store=Depends(get_quiz_store)):
    """푼 퀴즈의 문제, 내가 쓴 답, 정답과 해설. 아직 제출하지 않은 퀴즈는 정답과 해설을 가린다."""
    quiz = await store.get_quiz(user.id, quiz_id)
    if quiz is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    done = quiz["score"] is not None
    return {
        "quiz_id": quiz_id,
        "score": quiz["score"],
        "total": len(quiz["questions"]),
        "questions": [
            {
                "seq": q["seq"], "kind": q["kind"], "question": q["question"], "choices": q["choices"],
                "user_answer": q.get("user_answer") if done else None,
                "is_correct": q.get("is_correct") if done else None,
                "answer": q["answer"] if done else None,
                "explanation": q["explanation"] if done else None,
                "source": q["source"] if done else None,
            }
            for q in quiz["questions"]
        ],
    }
