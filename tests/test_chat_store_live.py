"""실제 DB 가 필요한 대화 저장소 테스트. 실행: uv run pytest -m db tests/test_chat_store_live.py"""

import pytest

from app.api.chat import ChatStore
from app.db.conn import async_pool

pytestmark = pytest.mark.db
GITHUB_ID = -990


@pytest.fixture
async def store_and_user():
    pool = async_pool(max_size=1)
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
