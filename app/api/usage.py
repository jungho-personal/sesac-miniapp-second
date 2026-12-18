"""하루 사용 횟수. 질문과 퀴즈 만들기가 같은 한도를 나눠 쓴다.

질문을 받는 순간 먼저 차감하고, 답을 만들지 못하면 되돌린다.
끝난 뒤에 세면 동시에 보낸 요청이 모두 한도 검사를 통과해 버린다.
"""

TODAY = "(now() AT TIME ZONE 'Asia/Seoul')::date"


async def reserve(pool, user_id: int, limit: int) -> bool:
    """한도가 남았으면 한 번 차감하고 True. 검사와 차감이 한 문장이라 동시 요청에도 넘지 않는다."""
    if limit <= 0:
        return False
    async with pool.connection() as conn:
        cur = await conn.execute(
            f"INSERT INTO usage_daily (user_id, day, questions) VALUES (%s, {TODAY}, 1) "
            "ON CONFLICT (user_id, day) DO UPDATE SET questions = usage_daily.questions + 1 "
            "WHERE usage_daily.questions < %s RETURNING questions",
            (user_id, limit),
        )
        return await cur.fetchone() is not None


async def refund(pool, user_id: int) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            f"UPDATE usage_daily SET questions = questions - 1 WHERE user_id = %s AND day = {TODAY} AND questions > 0",
            (user_id,),
        )
