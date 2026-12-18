# (앱 이름)

(이 앱이 누구의 어떤 문제를 푸는지 두세 줄로 적습니다. 괄호 안의 안내 글은 모두 지웁니다.)


## 공개 URL

(배포한 뒤 앱 주소를 적습니다)

## 파일 안내
(작성한 예시를 참고하여 AI 가 작성합니다.)

| 디렉토리 경로 | 파일 | 하는 일 |
|---|---|---|
| / | `README.md` | 프로젝트 소개 및 내역입니다.|
| / | `AGENTS.md` | Coding Assistant AI 의 규칙입니다.|


### 주요 기능

(이 앱으로 무엇을 할 수 있는지 기능 별로 작성)

### 시스템 구조

(어떤 파일이 있고 각 파일이 무슨 일을 하는지 적습니다. 이미지 생성 AI 로 그린 시스템 구조 그림을 함께 넣어도 좋습니다. 데이터 흐름, LangGraph 도식화 이미지, 시스템 아키텍처 다이어그램(System Architecture Diagram) 등 서비스를 처음보는 사람들의 이해를 돕기 위한 수준으로 제작합니다.)

### 핵심 AI 코드

(이 서비스의 핵심 AI 코드를 골라 붙이고 설명합니다. 시스템 프롬프트에 적은 역할과 규칙, LLM 에 무엇을 보내고 받은 답을 어떻게 쓰는지 적습니다)

### 테스트 결과

`requirements.md` 의 테스트 입력을 앱에 하나씩 넣고 확인할 점마다 예, 아니요를 적습니다.

| 번호 | 입력 | 확인할 점 | 결과(예, 아니요) |
|---|---|---|---|
| 1 | | | |
| 2 | | | |
| 3 | | | |
| 4 | | | |

### 자가 채점

`requirements.md` 의 요구사항 체크리스트를 앱에서 직접 눌러 보고 항목마다 예, 아니요로 확인합니다.

- 요구사항 체크리스트 ( )개 중 ( )개가 예입니다
- 안 된 항목: (번호와 까닭)

## 프롬프트와 수정 이력

Coding Assistant AI 가 파일을 바꿀 때마다 아래 표에 한 줄씩 더합니다(AGENTS.md 의 README 자동 기록 규칙).

| 날짜 | 받은 요청 | 바꾼 파일 | 바꾼 내용 |
|---|---|---|---|
| 2026-12-18 | 수업 복습을 돕는 RAG 미니 앱(질의응답, 대화 직후 퀴즈, GitHub 로그인) 기획과 작업 시작 | `docs/superpowers/specs/2026-12-18-review-helper-design.md` | 설계 문서를 새로 작성 (구조, 인덱싱, 검색, LangGraph 흐름, 퀴즈, 로그인, DB, 평가, 배포) |
| 2026-12-18 | 청크 방식 비교, 웹 검색과 판사 모델 후보 조사 후 추천안대로 진행. 개발 DB 는 Railway CLI 로 운영 DB 사용 | `docs/superpowers/specs/2026-12-18-review-helper-design.md`, `docs/superpowers/plans/2026-12-18-review-helper.md` | 설계 문서에 청크(쪽 검색 + 섹션 넓히기), Claude 웹 검색, 판단용·판사 모델, 개발용 스키마와 전용 계정을 반영하고 구현 계획(14개 작업)을 새로 작성 |
| 2026-12-18 | GitHub 에 저장소를 만들어 올리고 구현 시작 | `.gitignore` | 비밀값, 강의자료 PDF, 골든셋, 가상 환경을 git 에서 제외하도록 새로 작성 |
| 2026-12-18 | 구현 계획 Task 1: 프로젝트 뼈대와 설정 | `pyproject.toml`, `uv.lock`, `.env.example`, `app/__init__.py`, `app/config.py`, `tests/test_config.py` | 프로젝트 뼈대와 환경 설정 모듈(스키마와 JWT 비밀값 검증 포함)을 새로 작성 |
| 2026-12-18 | 구현 계획 Task 3: 파일 이름 읽기와 청크 나누기 | `indexing/naming.py`, `indexing/chunking.py`, `tests/test_naming.py`, `tests/test_chunking.py` | 파일 이름에서 일차와 제목을 읽는 함수와, 쪽 단위로 섹션 이름을 붙여 청크로 나누는 함수를 새로 작성 |
| 2026-12-18 | 구현 계획 Task 2: DB 스키마, 연결, 전용 계정 | `app/db/schema.py`, `app/db/conn.py`, `indexing/setup_db.py`, `indexing/create_role.py`, `tests/test_schema.py`, `tests/test_db_live.py` | 전용 스키마에만 표를 만드는 SQL 생성, search_path 를 고정한 연결, 스키마 만들기 명령과 전용 계정 만들기 명령을 새로 작성 |
| 2026-12-18 | 구현 계획 Task 7: GitHub 로그인과 허용 목록 | `app/auth.py`, `indexing/allow.py`, `tests/test_auth.py` | GitHub 팝업 로그인, 서명 토큰(7일), DB 허용 목록 확인과 `/api/me`, 허용 목록 관리 명령을 새로 작성 |
| 2026-12-18 | 구현 계획 Task 4: 문서 파싱, 임베딩, 적재 명령 | `app/rag/keywords.py`, `app/rag/embed.py`, `indexing/parse.py`, `indexing/run.py`, `indexing/chunking.py`, `app/config.py`, `tests/conftest.py`, `tests/test_keywords.py`, `tests/test_indexing_run.py`, `tests/test_chunking.py`, `tests/test_config.py` | 한국어 낱말 나누기, 임베딩, 문서 파싱, 해시로 중복을 거르는 인덱싱 명령을 새로 작성. 섹션 이름의 마크다운 기호를 떼고, 빈 환경 변수는 기본값으로 처리하도록 수정 |
| 2026-12-18 | 구현 계획 Task 5, 6: 검색과 질문 그래프 | `app/models.py`, `app/rag/search.py`, `app/rag/rerank.py`, `app/rag/prompts.py`, `app/graph/state.py`, `app/graph/nodes.py`, `app/graph/build.py`, `tests/fakes.py`, `tests/test_search.py`, `tests/test_rerank.py`, `tests/test_graph.py`, `pyproject.toml` | 하이브리드 검색(RRF), 판단용 모델 리랭킹, 섹션 넓히기, 프롬프트, LangGraph 라우터 그래프(분류, 일차 요약, 검색, 답 쓰기, 근거 확인)와 스트리밍 이벤트를 새로 작성 |
| 2026-12-18 | 구현 계획 Task 8: 대화 API 와 스트리밍 | `app/api/__init__.py`, `app/api/chat.py`, `app/main.py`, `tests/test_chat_api.py` | 대화 목록과 메시지 조회, 질문 SSE 스트리밍(하루 한도, 60초 제한, 오류 이벤트)과 보안 헤더를 갖춘 앱 생성 함수를 새로 작성 |
| 2026-12-18 | 설정 확인 후 실제 인덱싱 진행, OT 와 커리큘럼 등 안내 자료 3개는 제외 | `indexing/run.py`, `indexing/chunking.py`, `indexing/parse.py`, `indexing/setup_db.py`, `tests/conftest.py`, `tests/test_chunking.py`, `tests/test_indexing_run.py`, `tests/test_search_live.py`, `.env.example`, `docs/superpowers/specs/2026-12-18-review-helper-design.md` | 강의 파일만 넣도록 인덱싱 명령 수정, 문서 파싱을 OCR 강제로 변경, 실제 파싱 결과에 맞춘 청크 규칙 보완, 스키마 생성 권한과 Windows 비동기 연결 문제 수정, 인덱싱·검색 DB 테스트 6개 추가 |
| 2026-12-18 | 안내 자료를 뺀 강의자료 전체 인덱싱 후 이어서 화면 작업 진행 | `web/index.html`, `web/app.js`, `web/style.css`, `app/main.py`, `dev_server.py`, `tests/test_chat_api.py`, `.claude/launch.json` | 로그인·대화·근거 보기·퀴즈 영역 화면 추가, 답의 굵게·목록을 안전하게 그리기, 정적 화면 제공, Windows 용 로컬 개발 서버 추가 |
| 2026-12-18 | 대화 직후 퀴즈 기능 추가 | `app/quiz/__init__.py`, `app/quiz/service.py`, `app/api/quiz.py`, `app/main.py`, `tests/test_quiz.py` | 대화에서 인용된 강의 근거로 문제(4지선다와 단답)를 만들고, 모양이 틀리거나 근거 번호가 없는 문항은 버리는 서비스, 제출 채점(단답은 판단용 모델), 퀴즈 기록 API 와 본인 것만 접근하는 저장소를 새로 작성 |
