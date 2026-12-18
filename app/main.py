"""앱 만들기. 설정은 수명 주기에서 늦게 읽어, import 만으로는 .env 가 필요하지 않다."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.chat import router as chat_router
from app.auth import router as auth_router
from app.config import Settings, get_settings
from app.db.conn import async_pool
from app.models import get_models


def _frame_ancestors(app: FastAPI) -> str:
    settings = getattr(app.state, "settings", None)
    return settings.frame_ancestors if settings else "'self'"


def _lifespan(settings: Settings | None):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        from app.graph.build import build_graph

        s = settings or get_settings()
        app.state.settings = s
        pool = async_pool(s)
        await pool.open()
        try:
            checkpointer = AsyncPostgresSaver(pool)  # 표는 별도 명령으로 만든다
            app.state.pool = pool
            app.state.graph = build_graph(get_models(), s, pool, checkpointer)
            yield
        finally:
            await pool.close()

    return lifespan


def create_app(settings: Settings | None = None, with_lifespan: bool = True) -> FastAPI:
    app = FastAPI(lifespan=_lifespan(settings) if with_lifespan else None)
    if settings:
        app.state.settings = settings

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = f"frame-ancestors {_frame_ancestors(request.app)}"
        return response

    app.include_router(auth_router)
    app.include_router(chat_router)
    return app


app = create_app()
