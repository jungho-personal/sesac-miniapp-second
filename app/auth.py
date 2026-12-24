"""GitHub 로그인(팝업), 서명된 토큰, 허용 목록, 초대 코드.

허용 목록에 없는 사람은 GitHub 로그인 뒤 초대 코드를 한 번 입력하면 등록된다.

쿠키를 쓰지 않는다(나중에 iframe 에 넣기 때문). 토큰은 Authorization: Bearer 로 보낸다.
"""

import html
import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.config import Settings, get_settings

GITHUB_AUTHORIZE = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN = "https://github.com/login/oauth/access_token"
GITHUB_USER = "https://api.github.com/user"
ACCESS_DAYS = 7
STATE_MINUTES = 10
INVITE_MINUTES = 10
MAX_INVITE_ATTEMPTS = 5  # 한 사람이 INVITE_MINUTES 동안 틀릴 수 있는 횟수
ALLOWED_CACHE_SECONDS = 30

_attempts: dict[int, list[float]] = {}  # github_id -> 틀린 시각들 (서버 한 대 기준)
_allowed_cache: dict[int, tuple[float, bool]] = {}  # users.id -> (만료 시각, 허용 여부)

router = APIRouter()


@dataclass(frozen=True)
class User:
    id: int
    login: str


# ---------- 토큰 ----------


def _encode(claims: dict, settings: Settings, ttl: timedelta, typ: str) -> str:
    exp = datetime.now(timezone.utc) + ttl
    return jwt.encode({**claims, "exp": exp, "typ": typ}, settings.jwt_secret, algorithm="HS256")


def _decode(token: str, settings: Settings, typ: str) -> dict:
    # 알고리즘을 HS256 으로 못 박고, 용도(typ)가 다르면 거부한다
    claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"], options={"require": ["exp"]})
    if claims.get("typ") != typ:
        raise jwt.InvalidTokenError("typ")
    return claims


def issue_token(user: User, settings: Settings) -> str:
    return _encode({"sub": str(user.id), "login": user.login}, settings, timedelta(days=ACCESS_DAYS), "access")


def decode_access_token(token: str, settings: Settings) -> User:
    claims = _decode(token, settings, "access")
    return User(id=int(claims["sub"]), login=claims["login"])


def make_state(settings: Settings) -> str:
    return _encode({"nonce": secrets.token_urlsafe(16)}, settings, timedelta(minutes=STATE_MINUTES), "oauth_state")


def check_state(state: str, settings: Settings) -> None:
    _decode(state, settings, "oauth_state")


def _login_required() -> HTTPException:
    return HTTPException(status_code=401, detail="로그인이 필요합니다.")


async def still_allowed(request: Request, user: User) -> bool:
    """토큰을 받은 뒤 차단되거나 목록에서 빠진 사람을 걸러 낸다. 결과는 잠깐 기억해 둔다.

    토큰에 적힌 아이디가 아니라 사용자 번호로 확인한다(GitHub 아이디는 바꿀 수 있다).
    """
    hit = _allowed_cache.get(user.id)
    now = time.monotonic()
    if hit and hit[0] > now:
        return hit[1]
    async with request.app.state.pool.connection() as conn:
        ok = await user_allowed(conn, user.id)
    if len(_allowed_cache) > 5000:
        _allowed_cache.clear()
    _allowed_cache[user.id] = (now + ALLOWED_CACHE_SECONDS, ok)
    return ok


def forget_allowed() -> None:
    """차단이나 해제가 바로 적용되게 기억해 둔 결과를 버린다."""
    _allowed_cache.clear()


async def current_user(request: Request, settings: Settings = Depends(get_settings)) -> User:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _login_required()
    try:
        user = decode_access_token(token.strip(), settings)
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise _login_required() from None
    if not await still_allowed(request, user):
        raise _login_required()
    return user


def admin_set(settings: Settings) -> set[str]:
    return {x.strip().lower() for x in settings.admin_logins.split(",") if x.strip()}


def is_admin(user: User, settings: Settings) -> bool:
    return user.login.lower() in admin_set(settings)


async def admin_user(user: User = Depends(current_user), settings: Settings = Depends(get_settings)) -> User:
    if not is_admin(user, settings):
        raise HTTPException(status_code=403, detail="관리자만 쓸 수 있습니다.")
    return user


# ---------- DB (테스트에서 바꿔 끼울 수 있게 모듈 함수로 둔다) ----------


def get_pool(request: Request):
    return request.app.state.pool


async def login_status(conn, login: str, github_id: int) -> str:
    """'allowed', 'blocked', 'unknown', 'taken' 가운데 하나.

    GitHub 아이디는 바꿀 수 있고 버려진 아이디는 남이 가져갈 수 있다. 그래서 허용과 차단은
    바뀌지 않는 GitHub 번호에 묶는다. 로컬 명령으로 아이디만 넣은 줄은 첫 로그인 때 번호를 묶는다.
    """
    key = login.lower()
    cur = await conn.execute("SELECT login, blocked FROM allowed_logins WHERE github_id = %s", (github_id,))
    row = await cur.fetchone()
    if row is not None:
        if row[0] != key:  # 본인이 아이디를 바꿨다. 목록의 이름도 따라 바꾼다(그 이름을 쓰는 줄이 없을 때만)
            await conn.execute(
                "UPDATE allowed_logins SET login = %s WHERE github_id = %s "
                "AND NOT EXISTS (SELECT 1 FROM allowed_logins WHERE login = %s)",
                (key, github_id, key),
            )
        return "blocked" if row[1] else "allowed"
    cur = await conn.execute("SELECT github_id, blocked FROM allowed_logins WHERE login = %s", (key,))
    row = await cur.fetchone()
    if row is None:
        return "unknown"
    if row[0] is None:
        await conn.execute(
            "UPDATE allowed_logins SET github_id = %s WHERE login = %s AND github_id IS NULL", (github_id, key)
        )
        return "blocked" if row[1] else "allowed"
    return "taken"  # 같은 이름이 다른 사람의 번호에 묶여 있다. 초대 코드로도 들이지 않는다


async def user_allowed(conn, user_id: int) -> bool:
    cur = await conn.execute(
        "SELECT NOT a.blocked FROM users u JOIN allowed_logins a "
        "ON a.github_id = u.github_id OR (a.github_id IS NULL AND a.login = lower(u.login)) "
        "WHERE u.id = %s ORDER BY a.github_id NULLS LAST LIMIT 1",
        (user_id,),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def add_allowed(conn, login: str, via: str, github_id: int) -> None:
    await conn.execute(
        "INSERT INTO allowed_logins (login, via, github_id) VALUES (%s, %s, %s) ON CONFLICT (login) DO NOTHING",
        (login.lower(), via, github_id),
    )


async def list_members(conn) -> list[dict]:
    cur = await conn.execute("SELECT login, blocked, via, created_at FROM allowed_logins ORDER BY created_at DESC, login")
    return [
        {"login": r[0], "blocked": r[1], "via": r[2], "created_at": r[3].isoformat()} for r in await cur.fetchall()
    ]


async def member_stats(conn, login: str) -> dict | None:
    """가입자 한 명의 이용 횟수. 대화 내용은 읽지 않는다. 목록에 없는 아이디면 None."""
    cur = await conn.execute(
        # 사용자는 GitHub 번호로 찾는다. 아직 번호를 묶지 않은 줄만 아이디로 찾는다
        "WITH who AS (SELECT u.id FROM allowed_logins a JOIN users u "
        "  ON u.github_id = a.github_id OR (a.github_id IS NULL AND lower(u.login) = a.login) "
        "  WHERE a.login = %(login)s ORDER BY u.id DESC LIMIT 1), "
        "msg AS (SELECT m.thread_id, m.role, m.created_at FROM messages m "
        "  JOIN conversations c ON c.thread_id = m.thread_id WHERE c.user_id IN (SELECT id FROM who)), "
        "quiz AS (SELECT id, score, created_at FROM quizzes WHERE user_id IN (SELECT id FROM who)) "
        "SELECT (SELECT count(DISTINCT thread_id) FROM msg), "
        "  (SELECT count(*) FROM msg WHERE role = 'user'), "
        "  (SELECT count(*) FROM quiz), "
        "  (SELECT count(*) FROM quiz_questions WHERE quiz_id IN (SELECT id FROM quiz)), "
        "  (SELECT count(score) FROM quiz), "
        "  GREATEST((SELECT max(created_at) FROM msg), (SELECT max(created_at) FROM quiz)) "
        "FROM allowed_logins WHERE login = %(login)s",
        {"login": login.lower()},
    )
    r = await cur.fetchone()
    if r is None:
        return None
    return {
        "login": login.lower(), "conversations": r[0], "questions": r[1], "quizzes": r[2],
        "quiz_questions": r[3], "submitted": r[4], "last_at": r[5].isoformat() if r[5] else None,
    }


async def set_blocked(conn, login: str, blocked: bool) -> bool:
    """목록에 있는 아이디면 차단 여부를 바꾸고 True 를 돌려준다."""
    cur = await conn.execute(
        "UPDATE allowed_logins SET blocked = %s WHERE login = %s RETURNING login", (blocked, login.lower())
    )
    return await cur.fetchone() is not None


async def upsert_user(conn, github_id: int, login: str) -> User:
    cur = await conn.execute(
        "INSERT INTO users (github_id, login) VALUES (%s, %s) "
        "ON CONFLICT (github_id) DO UPDATE SET login = EXCLUDED.login RETURNING id, login",
        (github_id, login),
    )
    row = await cur.fetchone()
    return User(id=row[0], login=row[1])


# ---------- HTML ----------


def _page(body: str, status: int = 200) -> HTMLResponse:
    html = (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>로그인</title></head>"
        f'<body style="font-family:sans-serif;padding:2rem">{body}</body></html>'
    )
    return HTMLResponse(html, status_code=status)


def _success_page(token: str) -> HTMLResponse:
    # 토큰을 JSON 으로 직렬화하고 < 를 이스케이프해 script 블록을 벗어나지 못하게 한다
    payload = json.dumps({"type": "review-auth", "token": token}).replace("<", "\\u003c")
    body = (
        '<p id="msg">로그인되었습니다.</p>'
        "<script>"
        f"const payload = {payload};"
        "if (window.opener) {"
        "window.opener.postMessage(payload, window.location.origin);"
        "window.close();"
        "} else {"
        'document.getElementById("msg").textContent = '
        '"로그인되었습니다. 이 창을 닫고 원래 화면으로 돌아가 주세요.";'
        "}"
        "</script>"
    )
    return _page(body)


NOT_ALLOWED = "<p>허용된 수강생만 이용할 수 있습니다.</p>"


def _invite_page(ticket: str, message: str = "", status: int = 200) -> HTMLResponse:
    note = f'<p style="color:#b3261e">{html.escape(message)}</p>' if message else ""
    body = (
        "<h2>초대 코드 입력</h2>"
        "<p>처음 로그인하셨습니다. 수업에서 안내받은 초대 코드를 입력해 주세요.</p>"
        f"{note}"
        '<form method="post" action="/auth/invite">'
        f'<input type="hidden" name="ticket" value="{html.escape(ticket, quote=True)}">'
        '<input type="password" name="code" autocomplete="off" required autofocus '
        'aria-label="초대 코드" style="font-size:1rem;padding:.5rem;width:16rem">'
        ' <button type="submit" style="font-size:1rem;padding:.5rem 1rem">확인</button>'
        "</form>"
    )
    return _page(body, status)


def register_attempt(github_id: int) -> bool:
    """초대 코드 시도를 기록하고, 아직 한도 안이면 True.

    검사와 기록 사이에 기다림(await)이 없어야 한다. 그래야 동시에 보낸 요청도 하나씩 세어진다.
    """
    now = time.monotonic()
    recent = [t for t in _attempts.get(github_id, []) if now - t < INVITE_MINUTES * 60]
    if len(_attempts) > 5000:
        _attempts.clear()
    if len(recent) >= MAX_INVITE_ATTEMPTS:
        _attempts[github_id] = recent
        return False
    recent.append(now)
    _attempts[github_id] = recent
    return True


def _fail_page() -> HTMLResponse:
    return _page("<p>GitHub 로그인에 실패했습니다. 창을 닫고 다시 시도해 주세요.</p>", 502)


# ---------- 라우트 ----------


def _callback_url(request: Request) -> str:
    url = str(request.url_for("github_callback"))
    # Railway 같은 프록시 뒤에서는 http 로 들어올 수 있다
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if proto in ("http", "https") and not url.startswith(proto + "://"):
        url = proto + url[url.index("://"):]
    return url


@router.get("/auth/github/login")
def github_login(request: Request, settings: Settings = Depends(get_settings)):
    query = urlencode(
        {
            "client_id": settings.github_client_id,
            "redirect_uri": _callback_url(request),
            "state": make_state(settings),
        }
    )  # scope 는 보내지 않는다(공개 프로필만)
    return RedirectResponse(f"{GITHUB_AUTHORIZE}?{query}", status_code=302)


async def _fetch_github_user(code: str, redirect_uri: str, settings: Settings) -> dict:
    async with httpx.AsyncClient(timeout=10) as http:
        r = await http.post(
            GITHUB_TOKEN,
            headers={"Accept": "application/json"},
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        r.raise_for_status()
        access_token = r.json().get("access_token")
        if not access_token:
            raise ValueError("토큰 없음")
        u = await http.get(
            GITHUB_USER,
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        )
        u.raise_for_status()
        info = u.json()
    if not isinstance(info.get("id"), int) or not isinstance(info.get("login"), str):
        raise ValueError("사용자 정보 형식 오류")
    return info


@router.get("/auth/github/callback", name="github_callback")
async def github_callback(
    request: Request,
    code: str = "",
    state: str = "",
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
):
    try:
        check_state(state, settings)
    except jwt.InvalidTokenError:
        return _page("<p>잘못된 로그인 요청입니다. 창을 닫고 다시 시도해 주세요.</p>", 400)
    if not code:
        return _page("<p>잘못된 로그인 요청입니다. 창을 닫고 다시 시도해 주세요.</p>", 400)

    try:
        info = await _fetch_github_user(code, _callback_url(request), settings)
    except (httpx.HTTPError, ValueError):
        return _fail_page()

    async with pool.connection() as conn:
        status = await login_status(conn, info["login"], info["id"])
        if status == "allowed":
            user = await upsert_user(conn, info["id"], info["login"])
            return _success_page(issue_token(user, settings))
    if status == "unknown" and settings.invite_code:
        # 초대 코드를 입력할 동안만 쓰는 표. GitHub 가 확인해 준 아이디를 담는다.
        ticket = _encode(
            {"gid": info["id"], "login": info["login"]}, settings, timedelta(minutes=INVITE_MINUTES), "invite"
        )
        return _invite_page(ticket)
    return _page(NOT_ALLOWED, 403)


@router.post("/auth/invite")
async def use_invite_code(request: Request, settings: Settings = Depends(get_settings), pool=Depends(get_pool)):
    if not settings.invite_code:
        raise HTTPException(status_code=404)
    form = parse_qs((await request.body()).decode("utf-8", "replace"), keep_blank_values=True)
    ticket = (form.get("ticket") or [""])[0]
    code = (form.get("code") or [""])[0].strip()
    try:
        claims = _decode(ticket, settings, "invite")
        github_id, login = int(claims["gid"]), str(claims["login"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        return _page("<p>입력 시간이 지났습니다. 창을 닫고 다시 로그인해 주세요.</p>", 400)

    # DB 를 기다리기 전에 먼저 센다(맞는 코드도 한 번으로 센다)
    if not register_attempt(github_id):
        return _page("<p>여러 번 시도했습니다. 10분 뒤에 다시 시도해 주세요.</p>", 429)

    async with pool.connection() as conn:
        status = await login_status(conn, login, github_id)
        if status in ("blocked", "taken"):
            return _page(NOT_ALLOWED, 403)
        if status == "unknown":
            # 길이와 내용이 새지 않게 일정 시간 비교를 쓴다
            if not secrets.compare_digest(code.encode(), settings.invite_code.encode()):
                return _invite_page(ticket, "초대 코드가 맞지 않습니다.", 403)
            await add_allowed(conn, login.lower(), "invite", github_id)
        user = await upsert_user(conn, github_id, login)
    forget_allowed()
    return _success_page(issue_token(user, settings))


@router.get("/api/me")
def me(user: User = Depends(current_user), settings: Settings = Depends(get_settings)):
    return {"login": user.login, "is_admin": is_admin(user, settings)}
