# 답 생성 유지, 퀴즈 조건, 가입자 이용 현황 구현 계획

**Spec:** `docs/superpowers/specs/2026-12-24-background-answer-design.md`

**Global Constraints:** 표를 바꾸지 않는다. 모델과 근거 글은 `textContent` 로만 넣는다. 모델을 부르는 동안 DB 연결을 쥐지 않는다. 서버 한 대 기준. 배포와 `main` 병합은 하지 않는다.

## Review Focus

- 같은 대화에 질문을 동시에 두 번 보냄 → 하나만 받고 나머지는 409, 횟수는 한 번만 차감
- 답이 저장된 직후 돌아옴 → 답이 두 번 그려지지 않음
- 퀴즈를 만드는 중 이동했다 복귀 → 두 번 만들지 않음
- 퀴즈를 만드는 동안 끝난 답 → 다음 퀴즈의 새 답으로 침
- 로그인한 적 없는 가입자 → 0으로 표시

## Task 1: 퀴즈 조건 (`app/api/quiz.py`, `tests/test_quiz.py`, `tests/test_chat_store_live.py`)

- `QuizStore.quiz_state(thread_id) -> {quiz_id, score, has_sources, fresh, now}`
- `GET /api/conversations/{id}/quiz -> {making, can_quiz, quizzed, open_quiz}`
- `POST` 는 미제출 퀴즈가 있으면 그대로 돌려주고, 새 답이 없으면 409

## Task 2: 답 생성 작업 (`app/answers.py`, `app/api/chat.py`, `app/main.py`, `tests/test_chat_api.py`)

- `AnswerJobs.claim(thread_id) -> AnswerJob | None`, `get`, `release`, `close`
- `AnswerJob.start(source)`, `AnswerJob.follow()`
- `GET /api/conversations/{id}/stream`: 진행 중이면 처음부터 다시 보내고, 없으면 204

## Task 3: 이용 현황 (`app/auth.py`, `app/api/admin.py`, `tests/test_admin.py`, `tests/test_chat_store_live.py`)

- `auth.member_stats(conn, login) -> dict | None`
- `GET /api/admin/members/{login}/stats`, 관리자만, 목록에 없으면 404

## Task 4: 화면 (`web/`)

- 화면을 옮길 때마다 번호를 올려, 늦게 온 응답이 다른 대화에 그려지지 않게 한다
- 퀴즈 영역은 Task 1 의 상태로만 그린다. 가입자 창은 버튼과 Esc 로 닫는다

각 Task 는 실패하는 테스트를 먼저 쓰고, 마지막에 전체 단위 테스트, 가짜 모델 화면 확인, 실제 DB·모델 확인을 한다.
