"""실제 DB 가 필요한 대화 저장소 테스트. 실행: uv run pytest -m db tests/test_chat_store_live.py"""

import pytest

from app.api.chat import ChatStore
from app.db.conn import async_pool

pytestmark = pytest.mark.db
GITHUB_ID = -990


@pytest.fixture
async def store_and_user():
    pool = async_pool(max_size=4)
    await pool.open()
    async with pool.connection() as c:
        cur = await c.execute(
            "INSERT INTO users (github_id, login) VALUES (%s, 'zz-test-store') "
            "ON CONFLICT (github_id) DO UPDATE SET login = EXCLUDED.login RETURNING id", (GITHUB_ID,))
        user_id = (await cur.fetchone())[0]
    try:
        yield ChatStore(pool), user_id
    finally:
        async with pool.connection() as c:
            await c.execute("DELETE FROM quizzes WHERE user_id = %s", (user_id,))
            await c.execute("DELETE FROM allowed_logins WHERE github_id = %s", (GITHUB_ID,))
            await c.execute(
                "DELETE FROM messages WHERE thread_id IN (SELECT thread_id FROM conversations WHERE user_id = %s)",
                (user_id,))
            await c.execute("DELETE FROM conversations WHERE user_id = %s", (user_id,))
            await c.execute("DELETE FROM users WHERE id = %s", (user_id,))
        await pool.close()


async def test_conversation_without_messages_is_not_listed(store_and_user):
    store, user_id = store_and_user
    empty = await store.create_conversation(user_id)
    used = await store.create_conversation(user_id)
    await store.add_message(used, "user", "물음")
    listed = [c["thread_id"] for c in await store.list_conversations(user_id)]
    assert listed == [used] and empty not in listed


async def test_reserve_never_exceeds_limit_under_concurrency(store_and_user):
    import asyncio

    store, user_id = store_and_user
    try:
        results = await asyncio.gather(*[store.reserve_question(user_id, 3) for _ in range(10)])
        assert sum(results) == 3  # 동시에 10번 요청해도 3번만 통과한다
        await store.refund_question(user_id)
        assert await store.reserve_question(user_id, 3) is True
        assert await store.reserve_question(user_id, 3) is False
    finally:
        async with store.pool.connection() as c:
            await c.execute("DELETE FROM usage_daily WHERE user_id = %s", (user_id,))


async def test_quiz_state_and_member_stats(store_and_user):
    from app import auth
    from app.api.quiz import QuizStore
    from app.quiz.service import QuizItem

    store, user_id = store_and_user
    quizzes = QuizStore(store.pool)
    item = QuizItem(kind="short", question="예시?", choices=[], answer="답", explanation="해설", source_chunk_id=1)
    cited = {"cited": [{"n": 1, "chunk_id": 1}], "web": []}
    async with store.pool.connection() as c:
        await auth.add_allowed(c, "zz-test-store", "manual", GITHUB_ID)
        zero = await auth.member_stats(c, "zz-test-store")
        assert await auth.member_stats(c, "zz-test-nobody") is None
    assert (zero["conversations"], zero["questions"], zero["quizzes"], zero["last_at"]) == (0, 0, 0, None)

    await store.create_conversation(user_id)  # 빈 대화는 세지 않는다
    t = await store.create_conversation(user_id)
    await store.add_message(t, "user", "물음")
    await store.add_message(t, "assistant", "근거 없는 답", sources={"cited": [], "web": []})
    s = await quizzes.quiz_state(t)
    assert (s["quiz_id"], s["has_sources"], s["fresh"]) == (None, False, False)
    await store.add_message(t, "assistant", "답", sources=cited)
    before = await quizzes.quiz_state(t)
    assert before["fresh"] is True
    await store.add_message(t, "assistant", "만드는 동안 끝난 답", sources=cited)
    quiz_id, _ = await quizzes.create_quiz(user_id, t, [item, item], before["now"])
    s = await quizzes.quiz_state(t)
    assert (s["quiz_id"], s["score"], s["fresh"]) == (quiz_id, None, True)
    await quizzes.create_quiz(user_id, t, [item], s["now"])
    s = await quizzes.quiz_state(t)
    assert s["quiz_id"] != quiz_id and s["fresh"] is False
    await quizzes.save_result(quiz_id, [], 0)
    async with store.pool.connection() as c:
        st = await auth.member_stats(c, "zz-test-store")
    assert st.pop("last_at")
    assert st == {"login": "zz-test-store", "conversations": 1, "questions": 1,
                  "quizzes": 2, "quiz_questions": 3, "submitted": 1}
