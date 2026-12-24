"""앱 만들기. 설정은 수명 주기에서 늦게 읽어, import 만으로는 .env 가 필요하지 않다."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.answers import AnswerJobs
from app.api.admin import router as admin_router
from app.api.chat import router as chat_router
from app.api.quiz import router as quiz_router
from app.auth import router as auth_router
from app.config import Settings, get_settings
from app.db.conn import async_pool
from app.models import get_models


WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def _frame_ancestors(app: FastAPI) -> str:
    settings = getattr(app.state, "settings", None)
    return settings.frame_ancestors if settings else "'self'"


def _lifespan(settings: Settings | None):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        from app.graph.build import build_graph
        from app.graph.web_agent import make_web_fn

        s = settings or get_settings()
        app.state.settings = s
        pool = async_pool(s)
        await pool.open()
        try:
            checkpointer = AsyncPostgresSaver(pool)  # 표는 별도 명령으로 만든다
            app.state.pool = pool
            models = get_models()
            app.state.graph = build_graph(models, s, pool, checkpointer, web_fn=make_web_fn(pool, models, s))
            yield
        finally:
            await app.state.answer_jobs.close()  # 횟수를 되돌리려면 DB 연결이 살아 있어야 한다
            await pool.close()

    return lifespan


def create_app(settings: Settings | None = None, with_lifespan: bool = True) -> FastAPI:
    # API 문서 화면은 공개 주소에서 열지 않는다
    app = FastAPI(lifespan=_lifespan(settings) if with_lifespan else None,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.answer_jobs = AnswerJobs()
    app.state.quiz_making = set()  # 퀴즈를 만드는 중인 대화
    if settings:
        app.state.settings = settings

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = f"frame-ancestors {_frame_ancestors(request.app)}"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    app.include_router(auth_router)
    app.include_router(chat_router)
    app.include_router(admin_router)
    app.include_router(quiz_router)

    # 화면(빌드 없는 정적 파일). 화면 자체에는 강의 내용이 없고, 내용은 모두 토큰이 필요한 API 로 받는다.
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    return app


app = create_app()
