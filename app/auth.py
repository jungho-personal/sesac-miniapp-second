"""GitHub 로그인(팝업), 서명된 토큰, 허용 목록.

쿠키를 쓰지 않는다(나중에 iframe 에 넣기 때문). 토큰은 Authorization: Bearer 로 보낸다.
"""

import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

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


def current_user(request: Request, settings: Settings = Depends(get_settings)) -> User:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _login_required()
    try:
        return decode_access_token(token.strip(), settings)
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise _login_required() from None


# ---------- DB (테스트에서 바꿔 끼울 수 있게 모듈 함수로 둔다) ----------


def get_pool(request: Request):
    return request.app.state.pool


async def is_allowed(conn, login: str) -> bool:
    cur = await conn.execute("SELECT 1 FROM allowed_logins WHERE login = %s", (login.lower(),))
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
        if not await is_allowed(conn, info["login"]):
            return _page("<p>허용된 수강생만 이용할 수 있습니다.</p>", 403)
        user = await upsert_user(conn, info["id"], info["login"])
    return _success_page(issue_token(user, settings))


@router.get("/api/me")
def me(user: User = Depends(current_user)):
    return {"login": user.login}  # DB 를 쓰지 않고 토큰만으로 답한다
