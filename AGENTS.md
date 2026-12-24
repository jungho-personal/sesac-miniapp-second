# 미니 앱: 복습 도우미

수업 강의자료를 근거로 질문에 답하고 퀴즈를 내는 복습용 앱입니다. 소개와 구조는 README.md, 설계는 `docs/superpowers/specs/2026-12-18-review-helper-design.md`, 구현 계획은 `docs/superpowers/plans/2026-12-18-review-helper.md` 에 있습니다.

## 규칙
- 작업 전에 requirements.md 를 먼저 읽는다
- 답, 화면 글, commit 메시지는 한국어로 쓴다 (Commit Message 예시:[JH] 첫 커밋)

## 하지 말 것
- .env 를 열거나 고치지 않는다
- API 키, 실명, 연락처를 코드, README, 화면 글, 답에 적지 않는다
- 묻지 않고 파일을 지우지 않는다

## README 자동 기록
- 파일을 바꾸는 요청을 받을 때마다 README.md 맨 아래 "프롬프트와 수정 이력" 표에 한 줄을 더한다
- 한 줄에는 날짜, 받은 요청(길면 핵심만 요약), 바꾼 파일, 바꾼 내용을 적는다
- 앞에 적힌 줄은 고치지 않는다
- 파일을 바꾸지 않은 질문은 적지 않는다
- 키, 실명, 연락처는 적지 않는다
- 다른 파일 수정 후 READEME.md를 수정했다는 기록은 제외한다.
- 프롬프트로 직접 READEME.md를 수정 요청한 경우에만 READEME.md를 수정했다고 기록을 남긴다.

## 자료와 DB 다루기
- 강의 PDF, 파싱 결과, 골든셋(`eval/golden*.json`)을 git 에 넣지 않는다. README, 테스트, 주석에 강의 원문을 옮겨 적지 않는다
- `.env.example` 에는 변수 이름과 모델 이름만 둔다. 키, DB 주소, 비밀값은 `.env` 에만 둔다
- `git add` 는 파일 경로를 지정한다 (`git add -A`, `git add .` 를 쓰지 않는다)
- DB 는 다른 프로젝트와 함께 쓴다. `review_dev`(개발), `review`(운영) 스키마만 쓰고 `public`, `inboxpilot` 스키마는 건드리지 않는다
- `indexing.create_role` 은 비밀번호가 든 주소를 출력하므로 사용자만 실행한다
- 로그인 없이 쓸 수 있는 주소로 배포하지 않는다. `/api/*` 는 모두 토큰이 필요하다
- 비용이 드는 실행(전체 인덱싱, 판사 모델 평가)과 배포, `review_dev` 삭제는 먼저 사용자에게 알리고 확인을 받는다
- 모델이 쓴 글과 근거 글은 화면에 `textContent` 로 넣는다 (`innerHTML` 금지)
- 허용·차단·사용자 판정은 GitHub 아이디가 아니라 계정 번호(`github_id`, `users.id`)로 한다. 아이디는 바뀌고 남이 가져갈 수 있다
- 모델이나 외부 API 를 부르는 동안 DB 연결을 쥐고 있지 않는다. 한도 검사와 차감은 한 SQL 문장으로 한다
- 서버는 한 대(`--workers 1`)로 띄운다. 초대 코드 시도 횟수, 허용 캐시, 만드는 중인 답(`app/answers.py`)과 퀴즈 표시를 메모리에 둔다

## 기술과 명령
- Python 3.11, uv, FastAPI, LangGraph, LangChain, PostgreSQL + pgvector, 빌드 없는 정적 화면(`web/`)
- 모델: 답 생성 Solar, 분류·리랭킹·근거 검증·채점 `claude-haiku-5-5`, 평가 판정 `claude-opus-5-5`. 모델 이름은 `.env` 로 바꾼다
- 설치: `uv sync`
- 단위 테스트: `uv run pytest -m "not db and not live"`
- 실제 DB 테스트: `uv run pytest -m db`
- 표 만들기: `uv run python -m indexing.setup_db`
- 인덱싱: `uv run python -m indexing.run` (`--dry-run`, `--only <파일>`, `--rebuild`, `--include-notices`)
- 새 강의자료 추가: `uv run python -m indexing.update` (`--dry-run`, `--yes`, `--only <파일>`). 개발 DB 에 넣고 운영 DB 에도 넣는다. 배포는 필요 없다. `--dry-run` 이 아닌 실행은 운영 DB 를 바꾸므로 사용자가 직접 실행한다
- 허용 목록: `uv run python -m indexing.allow add|remove|list <GitHub 아이디>`
- 가입: `.env` 의 `INVITE_CODE`(초대 코드, 비우면 꺼짐)와 `ADMIN_LOGINS`(관리자 아이디, 쉼표 구분). 초대 코드 값은 코드, 문서, 답에 적지 않는다
- 평가: `uv run python -m eval.run_eval` (`--no-judge` 는 무료, 판사 평가는 설정 하나에 2~4달러. 긴 유료 실행은 중간 저장과 `--resume` 을 쓴다)
- 로컬 서버: `uv run python dev_server.py` (Windows 에서 `uvicorn` 을 직접 실행하면 DB 비동기 연결이 실패한다). 로그인 버튼을 누르면 GitHub 없이 개발용 관리자 계정 `dev-tester` 로 들어간다(`review_dev` 에서만). 실제 GitHub 로그인은 `--github` 를 붙인다. 이 우회는 `dev_server.py` 에만 두고 `app/` 에 넣지 않는다

## 일하는 방식
- 기능을 고칠 때는 실패하는 테스트를 먼저 쓰고, 통과시킨 뒤 전체 단위 테스트를 돌린다
- 가짜 모델·가짜 저장소 테스트만으로 끝내지 않는다. 실제 DB 와 실제 모델로 한 번은 돌려 본다 (모델 출력 형식은 필드 이름을 명시한다)
- 작업은 `main` 이 아닌 작업 브랜치에서 하고, `main` 병합(곧 운영 배포)은 사용자 확인 뒤에 한다
- 설계나 계획과 다르게 정한 것은 설계 문서에 반영한다

## 현재 상태 (2026-12-20)
- 끝난 것: 설정, DB 스키마, 청크, 인덱싱(강의 파일 12개, 청크 308개, `review_dev`), 검색, LangGraph 라우터, 대화 API, 화면, 퀴즈, GitHub 로그인과 초대 코드, 가입자 관리, 웹 보완 검색, 골든셋 평가(결과는 README 의 "평가 결과")
- 배포 완료(2026-12-18): Railway 프로젝트의 `review-helper` 서비스, 스키마 `review`, 주소는 README 의 "공개 URL". `main` 에 푸시하면 자동으로 배포된다(2026-12-18 에 `feature/review-helper` 를 `main` 에 합쳤다). 그래서 `main` 에 합치거나 푸시하기 전에 사용자에게 확인한다. 배포는 `/readyz`(DB 연결 확인)가 200 이어야 새 버전으로 바뀐다. DB 는 내부망 주소로 붙는다. 운영 변수는 Railway 대시보드에 있고 로컬 `.env` 와 다르다(OAuth 앱, JWT 비밀값이 따로다)
- 계획의 Task 14개와 최종 검토를 모두 마쳤다. 테스트 입력과 결과는 `requirements.md` 와 README 의 "테스트 결과"에 있다
- 작업 브랜치 `feature/background-answer`(2026-12-24, 아직 배포하지 않음): 화면 연결과 분리된 답 생성, 새 답이 있어야 다시 켜지는 퀴즈, 가입자별 이용 횟수, 공지사항 탭. 설계는 `docs/superpowers/specs/2026-12-24-background-answer-design.md`. 이용자에게 보이는 변경은 `web/index.html` 의 공지사항 맨 위에도 적는다(관리자 기능 제외, 맨 위가 최신으로 늘 열려 있고 나머지는 접힌다)
- 미뤄 둔 작은 지적: 유사도가 낮아 바로 보완 단계로 갈 때 진행 표시 문구가 바뀌지 않는다. `/readyz` 가 요청마다 DB 연결을 하나 쓴다(결과를 몇 초 기억해 두면 된다). 보완 단계에 강의 근거 전체가 넘어가 웹 검색어에 강의 문장이 섞일 수 있다
- 할 일(사용자가 미뤄 둠): 답 생성 모델을 Solar 에서 Claude 로 바꾸기. 추천은 `claude-haiku-5-5`, 부족하면 `claude-sonnet-5-5`. 고칠 파일과 확인할 것은 `docs/Solar_to_Claude.md` 에 정리했다
- 할 일(수정 필요): "가장 최근 수업"이라고 물으면, 질문 시점 기준으로 가장 최신 강의자료를 확인해서 답하는 기능 추가. 지금은 일차 요약 경로로 가지만 일차 번호를 알 수 없어 "해당 일차 강의자료가 없습니다"라고 답한다(DB 에 들어 있는 가장 큰 일차를 찾아 쓰면 된다)
- 알려진 점: 웹 검색 도구는 기본 버전(`web_search_20250305`)을 쓴다(최신 버전은 느리고 출처가 붙지 않았다). `review_dev` 에 시험용 사용자 `dev-tester` 가 남아 있다(허용 목록에는 없다)
