"""관리자용: 가입자 목록과 이용 횟수 보기, 차단. 관리자는 ADMIN_LOGINS 에 적힌 GitHub 아이디다."""

from fastapi import APIRouter, Depends, HTTPException

from app import auth
from app.auth import User, admin_user, get_pool

router = APIRouter()


@router.get("/api/admin/members")
async def members(_: User = Depends(admin_user), pool=Depends(get_pool)):
    async with pool.connection() as conn:
        return await auth.list_members(conn)


@router.get("/api/admin/members/{login}/stats")
async def member_stats(login: str, _: User = Depends(admin_user), pool=Depends(get_pool)):
    async with pool.connection() as conn:
        stats = await auth.member_stats(conn, login.strip().lower())
    if stats is None:
        raise HTTPException(status_code=404, detail="목록에 없는 아이디입니다.")
    return stats


async def _set(login: str, blocked: bool, me: User, pool) -> dict:
    target = login.strip().lower()
    if blocked and target == me.login.lower():
        raise HTTPException(status_code=400, detail="자기 자신은 차단할 수 없습니다.")
    async with pool.connection() as conn:
        found = await auth.set_blocked(conn, target, blocked)
    if not found:
        raise HTTPException(status_code=404, detail="목록에 없는 아이디입니다.")
    auth.forget_allowed()
    return {"login": target, "blocked": blocked}


@router.post("/api/admin/members/{login}/block")
async def block(login: str, me: User = Depends(admin_user), pool=Depends(get_pool)):
    return await _set(login, True, me, pool)


@router.post("/api/admin/members/{login}/unblock")
async def unblock(login: str, me: User = Depends(admin_user), pool=Depends(get_pool)):
    return await _set(login, False, me, pool)
