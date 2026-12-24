"""퀴즈 만들기·채점·API 테스트. 모델과 저장소는 가짜로 바꿔 끼운다."""

import httpx
import pytest

from app.api.quiz import get_quiz_store
from app.auth import User, current_user
from app.config import get_settings
from app.main import create_app
from app.models import Models, get_models
from app.quiz.service import QuizItem, grade, generate_quiz
from tests.fakes import FakeModel
from tests.test_chat_api import make_settings

ME = User(id=1, login="tester-a")
OTHER = User(id=2, login="tester-b")
THREAD = "11111111-1111-1111-1111-111111111111"

CHUNKS = [
    {"chunk_id": 10, "day": 1, "title": "예시 강의", "page": 3, "content": "고양이는 포유류이다."},
    {"chunk_id": 11, "day": 1, "title": "예시 강의", "page": 4, "content": "물은 섭씨 100도에서 끓는다."},
]


def choice(source=10, answer="가", choices=("가", "나", "다", "라")):
    return {
        "kind": "choice", "question": "예시 질문?", "choices": list(choices),
        "answer": answer, "explanation": "예시 해설", "source_chunk_id": source,
    }


def short(source=11):
    return {
        "kind": "short", "question": "예시 단답?", "choices": [],
        "answer": "100도", "explanation": "예시 해설", "source_chunk_id": source,
    }


def models(items=None, verdicts=None):
    answer = FakeModel(structured={"QuizDraft": [{"items": items or []}]})
    decision = FakeModel(structured={"Verdict": verdicts or [{"correct": True}]})
    return Models(answer=answer, decision=decision)


# ---------- 서비스 ----------


async def test_drops_item_with_unknown_source():
    m = models([choice(10), short(11), choice(source=99)])
    items = await generate_quiz(CHUNKS, m)
    assert len(items) == 2 and {i.source_chunk_id for i in items} == {10, 11}


async def test_drops_choice_item_without_four_choices():
    m = models([choice(choices=("가", "나", "다")), short()])
    items = await generate_quiz(CHUNKS, m)
    assert [i.kind for i in items] == ["short"]


async def test_drops_choice_item_whose_answer_not_in_choices():
    m = models([choice(answer="마"), short()])
    items = await generate_quiz(CHUNKS, m)
    assert [i.kind for i in items] == ["short"]


def item(kind="choice"):
    return QuizItem.model_validate(choice() if kind == "choice" else short())


async def test_grade_choice_exact_match():
    m = models()
    assert await grade(item(), "  가 ", m) is True
    assert await grade(item(), "나", m) is False
    assert m.decision.count("Verdict") == 0


async def test_grade_short_uses_decision_model():
    m = models(verdicts=[{"correct": True}])
    assert await grade(item("short"), "백도", m) is True
    assert m.decision.count("Verdict") == 1


async def test_grade_short_empty_answer_is_wrong_without_model_call():
    m = models()
    assert await grade(item("short"), "   ", m) is False
    assert m.decision.count("Verdict") == 0


# ---------- API ----------


class FakeQuizStore:
    def __init__(self, cited=True, used=0):
        self.used = used
        self.answers = 1 if cited else 0  # 강의 근거가 있는 답의 수
        self.answers_at_quiz = 0  # 마지막 퀴즈를 만들 때 본 답의 수
        self.threads = {THREAD: 1}
        self.quizzes = {}  # id -> dict
        self.next_id = 1

    async def reserve_question(self, user_id, limit):
        if self.used >= limit:
            return False
        self.used += 1
        return True

    async def refund_question(self, user_id):
        self.used -= 1

    async def owns_thread(self, user_id, thread_id):
        return self.threads.get(thread_id) == user_id

    async def quiz_state(self, thread_id):
        mine = [k for k, v in self.quizzes.items() if v["thread_id"] == thread_id]
        last = max(mine, default=None)
        return {
            "quiz_id": last, "score": self.quizzes[last]["score"] if last else None,
            "has_sources": self.answers > 0, "fresh": self.answers > self.answers_at_quiz, "now": self.answers,
        }

    async def recent_chunks(self, thread_id, limit=8):
        return CHUNKS

    async def create_quiz(self, user_id, thread_id, items, created_at):
        self.answers_at_quiz = created_at
        qid = self.next_id
        self.next_id += 1
        questions = [
            {
                "id": qid * 100 + n, "seq": n, "kind": i.kind, "question": i.question,
                "choices": i.choices, "answer": i.answer, "explanation": i.explanation,
                "source": {"day": 1, "title": "예시 강의", "page": 3},
            }
            for n, i in enumerate(items, 1)
        ]
        self.quizzes[qid] = {"user_id": user_id, "thread_id": thread_id, "score": None, "questions": questions}
        return qid, questions

    async def get_quiz(self, user_id, quiz_id):
        q = self.quizzes.get(quiz_id)
        return q if q and q["user_id"] == user_id else None

    async def save_result(self, quiz_id, graded, score):
        if self.quizzes[quiz_id]["score"] is not None:
            return False
        self.quizzes[quiz_id]["score"] = score
        for qid, given, ok in graded:
            for q in self.quizzes[quiz_id]["questions"]:
                if q["id"] == qid:
                    q["user_answer"], q["is_correct"] = given, ok
        return True

    async def list_quizzes(self, user_id):
        return [
            {"quiz_id": k, "thread_id": v["thread_id"], "title": "t", "created_at": "2026-12-18T00:00:00+00:00",
             "score": v["score"], "total": len(v["questions"])}
            for k, v in self.quizzes.items() if v["user_id"] == user_id
        ]


def build(store, m, user=ME):
    settings = make_settings()
    app = create_app(settings, with_lifespan=False)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_quiz_store] = lambda: store
    app.dependency_overrides[get_models] = lambda: m
    app.dependency_overrides[current_user] = lambda: user
    return app


def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_quiz_without_lecture_sources_is_409():
    app = build(FakeQuizStore(cited=False), models([choice()]))
    async with client_for(app) as c:
        r = await c.post(f"/api/conversations/{THREAD}/quiz")
    assert r.status_code == 409
    assert r.json()["detail"] == "강의자료를 근거로 한 답이 있어야 문제를 만들 수 있습니다."


async def test_quiz_with_no_valid_items_is_502():
    app = build(FakeQuizStore(), models([choice(source=99)]))
    async with client_for(app) as c:
        r = await c.post(f"/api/conversations/{THREAD}/quiz")
    assert r.status_code == 502
    assert r.json()["detail"] == "문제를 만들지 못했습니다. 다시 시도해 주세요."


async def test_quiz_questions_hide_answers():
    app = build(FakeQuizStore(), models([choice(), short()]))
    async with client_for(app) as c:
        r = await c.post(f"/api/conversations/{THREAD}/quiz")
    assert r.status_code == 200
    body = r.json()
    assert body["quiz_id"] and len(body["questions"]) == 2
    for q in body["questions"]:
        assert set(q) == {"id", "seq", "kind", "question", "choices"}


async def make_quiz(c):
    r = await c.post(f"/api/conversations/{THREAD}/quiz")
    return r.json()


async def test_submit_scores_and_returns_sources():
    store = FakeQuizStore()
    app = build(store, models([choice(), short()], verdicts=[{"correct": False}]))
    async with client_for(app) as c:
        quiz = await make_quiz(c)
        q1, q2 = quiz["questions"]
        r = await c.post(f"/api/quizzes/{quiz['quiz_id']}/submit", json={"answers": {str(q1["id"]): "가", str(q2["id"]): "몰라"}})
        assert r.status_code == 200
        body = r.json()
        assert (body["score"], body["total"]) == (1, 2)
        first = body["results"][0]
        assert first["id"] == q1["id"] and first["is_correct"] is True
        assert first["answer"] == "가" and first["explanation"] == "예시 해설"
        assert first["source"] == {"day": 1, "title": "예시 강의", "page": 3}
        assert body["results"][1]["is_correct"] is False
        listing = await c.get("/api/quizzes")
    assert listing.json()[0]["score"] == 1


async def test_submit_twice_is_409():
    app = build(FakeQuizStore(), models([choice()]))
    async with client_for(app) as c:
        quiz = await make_quiz(c)
        url = f"/api/quizzes/{quiz['quiz_id']}/submit"
        assert (await c.post(url, json={"answers": {}})).status_code == 200
        assert (await c.post(url, json={"answers": {}})).status_code == 409


async def test_other_users_quiz_is_404():
    store = FakeQuizStore()
    m = models([choice()])
    async with client_for(build(store, m)) as c:
        quiz = await make_quiz(c)
    async with client_for(build(store, m, user=OTHER)) as c:
        r = await c.post(f"/api/quizzes/{quiz['quiz_id']}/submit", json={"answers": {}})
        assert r.status_code == 404
        assert (await c.get("/api/quizzes")).json() == []
        assert (await c.post(f"/api/conversations/{THREAD}/quiz")).status_code == 404


def test_draft_schema_names_item_fields():
    """모델에 주는 출력 형식에 문항의 필드 이름이 들어 있어야, 모델이 다른 이름을 지어내지 않는다."""
    from app.quiz.service import QuizDraft

    schema = QuizDraft.model_json_schema()
    item = schema["$defs"][schema["properties"]["items"]["items"]["$ref"].split("/")[-1]]
    assert set(item["required"]) >= {"kind", "question", "choices", "answer", "explanation", "source_chunk_id"}
    assert item["properties"]["kind"]["enum"] == ["choice", "short"]


def test_choices_are_shuffled_but_answer_kept():
    """모델은 정답을 첫 보기에 두는 버릇이 있어, 보기 순서를 섞는다."""
    import random

    from app.quiz.service import QuizItem, shuffle_choices

    item = QuizItem(kind="choice", question="물음", choices=["가", "나", "다", "라"], answer="가",
                    explanation="풀이", source_chunk_id=1)
    orders = {tuple(shuffle_choices(item, random.Random(seed)).choices) for seed in range(20)}
    assert len(orders) > 1
    for seed in range(20):
        out = shuffle_choices(item, random.Random(seed))
        assert sorted(out.choices) == ["가", "나", "다", "라"] and out.answer == "가"
    short = QuizItem(kind="short", question="물음", answer="답", explanation="풀이", source_chunk_id=1)
    assert shuffle_choices(short, random.Random(0)) == short


async def test_quiz_counts_against_daily_limit():
    store = FakeQuizStore(used=100)  # 기본 한도 100 을 이미 다 씀
    async with client_for(build(store, models([choice()]))) as c:
        r = await c.post(f"/api/conversations/{THREAD}/quiz")
    assert r.status_code == 429 and store.quizzes == {}


async def test_failed_quiz_generation_is_refunded():
    store = FakeQuizStore()
    async with client_for(build(store, models([]))) as c:
        r = await c.post(f"/api/conversations/{THREAD}/quiz")
    assert r.status_code == 502 and store.used == 0


async def test_long_short_answer_is_cut_before_grading(monkeypatch):
    from app.api import quiz as quiz_api

    seen = []

    async def fake_grade(item, given, m):
        seen.append(given)
        return False

    monkeypatch.setattr(quiz_api, "grade", fake_grade)
    store = FakeQuizStore()
    async with client_for(build(store, models([short()]))) as c:
        made = (await c.post(f"/api/conversations/{THREAD}/quiz")).json()
        qid = str(made["questions"][0]["id"])
        r = await c.post(f"/api/quizzes/{made['quiz_id']}/submit", json={"answers": {qid: "가" * 5000}})
    assert r.status_code == 200 and [len(x) for x in seen] == [quiz_api.MAX_ANSWER]


async def test_quiz_detail_shows_what_was_asked_and_answered():
    """퀴즈 기록에서 어떤 문제를 풀었고 무엇을 답했는지 다시 볼 수 있다."""
    store = FakeQuizStore()
    app = build(store, models([choice(), short()], verdicts=[{"correct": False}]))
    async with client_for(app) as c:
        quiz = await make_quiz(c)
        q1, q2 = quiz["questions"]
        await c.post(f"/api/quizzes/{quiz['quiz_id']}/submit", json={"answers": {str(q1["id"]): "가", str(q2["id"]): "몰라"}})
        r = await c.get(f"/api/quizzes/{quiz['quiz_id']}")
    assert r.status_code == 200
    body = r.json()
    assert (body["score"], body["total"]) == (1, 2)
    first, second = body["questions"]
    assert first["question"] == "예시 질문?" and sorted(first["choices"]) == ["가", "나", "다", "라"]
    assert (first["user_answer"], first["is_correct"], first["answer"]) == ("가", True, "가")
    assert (second["user_answer"], second["is_correct"], second["answer"]) == ("몰라", False, "100도")
    assert second["explanation"] == "예시 해설" and second["source"]["title"] == "예시 강의"


async def test_quiz_detail_hides_answers_until_submitted():
    store = FakeQuizStore()
    async with client_for(build(store, models([choice()]))) as c:
        quiz = await make_quiz(c)
        body = (await c.get(f"/api/quizzes/{quiz['quiz_id']}")).json()
    q = body["questions"][0]
    assert body["score"] is None and q["question"] == "예시 질문?"
    assert q["answer"] is None and q["explanation"] is None and q["is_correct"] is None


async def test_quiz_detail_of_other_user_is_404():
    store = FakeQuizStore()
    m = models([choice()])
    async with client_for(build(store, m)) as c:
        quiz = await make_quiz(c)
    async with client_for(build(store, m, user=OTHER)) as c:
        assert (await c.get(f"/api/quizzes/{quiz['quiz_id']}")).status_code == 404


# ---------- 다시 만들 수 있는 조건 ----------


async def submit_all(c, quiz):
    return await c.post(f"/api/quizzes/{quiz['quiz_id']}/submit", json={"answers": {}})


async def test_second_quiz_needs_a_new_answer():
    store = FakeQuizStore()
    async with client_for(build(store, models([choice()]))) as c:
        url = f"/api/conversations/{THREAD}/quiz"
        assert (await c.get(url)).json() == {"making": False, "can_quiz": True, "quizzed": False, "open_quiz": None}
        await submit_all(c, await make_quiz(c))
        assert (await c.get(url)).json() == {"making": False, "can_quiz": False, "quizzed": True, "open_quiz": None}
        r = await c.post(url)
        assert r.status_code == 409 and r.json()["detail"] == "새로 질문한 뒤에 다시 문제를 풀 수 있습니다."
        assert store.used == 1
        store.answers += 1
        assert (await c.get(url)).json()["can_quiz"] is True
        assert (await c.post(url)).status_code == 200


async def test_unsubmitted_quiz_is_resumed_not_remade():
    store = FakeQuizStore()
    async with client_for(build(store, models([choice()]))) as c:
        first = await make_quiz(c)
        state = (await c.get(f"/api/conversations/{THREAD}/quiz")).json()
        assert state["open_quiz"] == first and state["can_quiz"] is False
        assert set(first["questions"][0]) == {"id", "seq", "kind", "question", "choices"}  # 정답은 가린다
        store.answers += 1
        assert await make_quiz(c) == first
    assert store.used == 1 and len(store.quizzes) == 1


async def test_quiz_is_not_made_twice_at_once(monkeypatch):
    import asyncio

    from app.api import quiz as api

    entered, go = asyncio.Event(), asyncio.Event()

    async def slow(chunks, m, n):
        entered.set()
        await go.wait()
        return [QuizItem.model_validate(choice())]

    monkeypatch.setattr(api, "generate_quiz", slow)
    store = FakeQuizStore()
    url = f"/api/conversations/{THREAD}/quiz"
    async with client_for(build(store, models())) as c:
        first = asyncio.create_task(c.post(url))
        await entered.wait()
        store.answers += 1  # 만드는 동안 끝난 답은 다음 퀴즈의 새 답이다
        assert (await c.get(url)).json()["making"] is True
        assert (await c.post(url)).status_code == 409
        go.set()
        quiz = (await first).json()
        await submit_all(c, quiz)
        state = (await c.get(url)).json()
    assert store.used == 1 and state["making"] is False and state["can_quiz"] is True


async def test_quiz_state_of_other_user_is_404():
    async with client_for(build(FakeQuizStore(), models(), user=OTHER)) as c:
        assert (await c.get(f"/api/conversations/{THREAD}/quiz")).status_code == 404
