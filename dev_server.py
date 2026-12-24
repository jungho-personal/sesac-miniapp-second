"""로컬 개발 서버. 실행: uv run python dev_server.py

- GitHub 로그인을 건너뛴다. 로그인 버튼을 누르면 개발용 계정(관리자)으로 바로 들어간다.
  개발 스키마(review_dev)에서만 켜지고, 이 파일은 배포 이미지에 들어가지 않는다.
- 실제 GitHub 로그인을 시험하려면 `--github` 를 붙인다.
- Windows 의 기본 이벤트 루프에서는 DB 비동기 연결이 동작하지 않아, 루프를 바꿔서 uvicorn 을 띄운다.
  (배포 환경은 Linux 라 Dockerfile 의 uvicorn 명령을 그대로 쓴다.)
"""

import asyncio
import os
import sys

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import auth
from app.config import Settings, get_settings
from app.main import create_app

DEV_LOGIN = "dev-tester"
DEV_GITHUB_ID = -1  # 실제 GitHub 번호와 겹치지 않는다


def build_app(settings: Settings, with_lifespan: bool = True) -> FastAPI:
    """로그인 버튼이 GitHub 대신 개발용 계정의 토큰을 주는 앱. 나머지 인증은 운영과 같다."""
    if settings.db_schema != "review_dev":
        raise RuntimeError("로그인 건너뛰기는 review_dev 스키마에서만 쓸 수 있습니다. --github 를 붙여 실행하세요.")
    settings = settings.model_copy(update={"admin_logins": f"{settings.admin_logins},{DEV_LOGIN}"})
    app = create_app(settings, with_lifespan=with_lifespan)
    app.dependency_overrides[get_settings] = lambda: settings
    # 다른 사이트가 이 컴퓨터의 서버를 자기 주소처럼 꾸며 토큰을 읽지 못하게 한다
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    known: list[auth.User] = []
    still_allowed = auth.still_allowed

    async def dev_user(request: Request) -> auth.User:
        if not known:
            async with request.app.state.pool.connection() as conn:
                known.append(await auth.upsert_user(conn, DEV_GITHUB_ID, DEV_LOGIN))
        return known[0]

    async def allowed(request: Request, user: auth.User) -> bool:
        # 서버를 다시 켜도 받아 둔 토큰을 그대로 쓸 수 있게 번호로 확인한다
        return user.id == (await dev_user(request)).id or await still_allowed(request, user)

    auth.still_allowed = allowed

    async def dev_login(request: Request):
        page = auth._success_page(auth.issue_token(await dev_user(request), settings))
        # 팝업을 같은 탭에서 여는 브라우저에서는 토큰을 저장하고 앱 화면으로 돌아간다
        back = (
            "<script>if (!window.opener) {"
            'localStorage.setItem("review_token", payload.token); location.replace("/");'
            "}</script></body>"
        )
        return HTMLResponse(page.body.decode().replace("</body>", back))

    app.router.routes.insert(0, APIRoute("/auth/github/login", dev_login, methods=["GET"]))
    return app


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    target = "app.main:app" if "--github" in sys.argv[1:] else build_app(get_settings())
    port = int(os.environ.get("PORT", 8000))
    server = uvicorn.Server(uvicorn.Config(target, host="127.0.0.1", port=port, log_level="info"))
    asyncio.run(server.serve())
