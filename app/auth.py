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
_allowed_cache: dict[str, tuple[float, bool]] = {}  # login -> (만료 시각, 허용 여부)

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


async def still_allowed(request: Request, login: str) -> bool:
    """토큰을 받은 뒤 차단되거나 목록에서 빠진 사람을 걸러 낸다. 결과는 잠깐 기억해 둔다."""
    key = login.lower()
    hit = _allowed_cache.get(key)
    now = time.monotonic()
    if hit and hit[0] > now:
        return hit[1]
    async with request.app.state.pool.connection() as conn:
        ok = await is_allowed(conn, key)
    _allowed_cache[key] = (now + ALLOWED_CACHE_SECONDS, ok)
    return ok


def forget_allowed(login: str) -> None:
    _allowed_cache.pop(login.lower(), None)


async def current_user(request: Request, settings: Settings = Depends(get_settings)) -> User:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _login_required()
    try:
        user = decode_access_token(token.strip(), settings)
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise _login_required() from None
    if not await still_allowed(request, user.login):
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


async def login_status(conn, login: str) -> str:
    """'allowed', 'blocked', 'unknown' 가운데 하나."""
    cur = await conn.execute("SELECT blocked FROM allowed_logins WHERE login = %s", (login.lower(),))
    row = await cur.fetchone()
    if row is None:
        return "unknown"
    return "blocked" if row[0] else "allowed"


async def is_allowed(conn, login: str) -> bool:
    return await login_status(conn, login) == "allowed"


async def add_allowed(conn, login: str, via: str) -> None:
    await conn.execute(
        "INSERT INTO allowed_logins (login, via) VALUES (%s, %s) ON CONFLICT (login) DO NOTHING",
        (login.lower(), via),
    )


async def list_members(conn) -> list[dict]:
    cur = await conn.execute("SELECT login, blocked, via, created_at FROM allowed_logins ORDER BY created_at DESC, login")
    return [
        {"login": r[0], "blocked": r[1], "via": r[2], "created_at": r[3].isoformat()} for r in await cur.fetchall()
    ]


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


def _recent_attempts(github_id: int) -> list[float]:
    now = time.monotonic()
    recent = [t for t in _attempts.get(github_id, []) if now - t < INVITE_MINUTES * 60]
    _attempts[github_id] = recent
    return recent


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
        status = await login_status(conn, info["login"])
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

    recent = _recent_attempts(github_id)
    if len(recent) >= MAX_INVITE_ATTEMPTS:
        return _page("<p>여러 번 틀렸습니다. 10분 뒤에 다시 시도해 주세요.</p>", 429)

    async with pool.connection() as conn:
        status = await login_status(conn, login)
        if status == "blocked":
            return _page(NOT_ALLOWED, 403)
        if status == "unknown":
            # 길이와 내용이 새지 않게 일정 시간 비교를 쓴다
            if not secrets.compare_digest(code.encode(), settings.invite_code.encode()):
                recent.append(time.monotonic())
                return _invite_page(ticket, "초대 코드가 맞지 않습니다.", 403)
            await add_allowed(conn, login.lower(), "invite")
        user = await upsert_user(conn, github_id, login)
    forget_allowed(login)
    return _success_page(issue_token(user, settings))


@router.get("/api/me")
def me(user: User = Depends(current_user), settings: Settings = Depends(get_settings)):
    return {"login": user.login, "is_admin": is_admin(user, settings)}
