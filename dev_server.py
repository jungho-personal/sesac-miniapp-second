"""로컬 개발 서버. 실행: uv run python dev_server.py

Windows 의 기본 이벤트 루프에서는 DB 비동기 연결이 동작하지 않아, 루프를 바꿔서 uvicorn 을 띄운다.
(배포 환경은 Linux 라 Dockerfile 의 uvicorn 명령을 그대로 쓴다.)
"""

import asyncio
import sys

import uvicorn

if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    server = uvicorn.Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=8000, log_level="info"))
    asyncio.run(server.serve())
