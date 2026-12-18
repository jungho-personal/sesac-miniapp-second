# 복습 도우미 서버. API 와 정적 화면(web/)을 한 서비스로 띄운다.
FROM python:3.11-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

WORKDIR /srv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# 의존성은 잠금 파일 그대로, 개발용(테스트, 평가)은 빼고 설치한다
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# 서버에 필요한 것만 넣는다. 인덱싱, 평가, 테스트, 문서는 넣지 않는다
COPY app ./app
COPY web ./web

RUN useradd --create-home --uid 10001 appuser
USER appuser
ENV PATH="/srv/.venv/bin:$PATH"

# 서버는 한 대로 띄운다(초대 코드 시도 횟수와 허용 캐시를 메모리에 둔다).
# 프록시 뒤에서 https 주소를 바르게 알도록 전달 헤더를 믿는다.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
