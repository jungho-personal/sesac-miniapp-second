"""그래프의 노드. 노드 하나는 일 하나를 맡고, 바꿀 값만 돌려준다."""

import logging
import re
from typing import Literal

from langchain_core.messages import AIMessage
from pydantic import BaseModel, Field

from app.graph.state import GraphState
from app.graph.web_agent import MIXED_NOTICE, WEB_NOTICE
from app.rag.prompts import (
    ANSWER_SYSTEM,
    CLASSIFY_SYSTEM,
    CONDENSE_SYSTEM,
    GROUND_CHECK_SYSTEM,
    NO_EVIDENCE,
    SHORT_REPLY_SYSTEM,
    SUMMARY_SYSTEM,
    format_evidence,
)

log = logging.getLogger("app.graph")

RECENT = 6  # 모델에 보내는 최근 메시지 수
CONDENSE_AFTER = 12  # 메시지가 이보다 많아지면 앞부분을 요약한다
EXCERPT = 300
_CITE = re.compile(r"\[근거\s*(\d+)\]")
RETRY_NOTE = "\n\n(이전 답에 근거에 없는 내용이 있었습니다. 근거에 있는 내용만으로 다시 답하세요.)"


class Classification(BaseModel):
    route: Literal["day_summary", "lecture_qa", "other"] = Field(description="질문 유형")
    day: int | None = Field(default=None, description="질문이 가리키는 일차. 없으면 비움")
    query: str = Field(description="앞 대화를 반영해 스스로 뜻이 통하게 다시 쓴 질문")


class GroundCheck(BaseModel):
    # 필드 순서가 곧 모델이 쓰는 순서다. 따져 본 내용을 먼저 쓰고 판정을 나중에 내게 한다.
    reason: str = Field(description="답의 주장을 근거와 대조한 내용 한두 문장")
    unsupported: str = Field(default="", description="근거에 없는 문장을 답에서 그대로 옮긴 것. 없으면 빈 문자열")
    grounded: bool = Field(description="답의 사실 주장이 모두 근거에 있으면 true")
    missing: bool = Field(default=False, description="답이 질문의 일부나 전부를 강의자료에서 찾을 수 없다고 밝혔으면 true")


def _text(message) -> str:
    content = getattr(message, "content", message)
    if isinstance(content, list):  # Claude 는 내용을 블록 목록으로 줄 수 있다
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return str(content)


def _last_question(state: GraphState) -> str:
    for m in reversed(state["messages"]):
        if getattr(m, "type", "") == "human":
            return _text(m)
    return ""


def _history(state: GraphState, system: str) -> list:
    summary = state.get("summary") or ""
    if summary:
        system += f"\n\n[앞 대화 요약]\n{summary}"
    return [("system", system), *state["messages"][-RECENT:]]


def _numbered(docs) -> list[dict]:
    return [
        {"n": i, "chunk_id": d.chunk_id, "day": d.day, "title": d.title, "page": d.page,
         "section": d.section, "content": d.content}
        for i, d in enumerate(docs, start=1)
    ]


def clean_excerpt(content: str, limit: int = EXCERPT) -> str:
    """화면의 "근거 보기"에 보여 줄 발췌. 제목과 문장만 남긴다.

    슬라이드의 그림에서 읽힌 글자는 "상자", "화살표" 같은 짧은 낱말이 줄마다 흩어져 있다.
    제목 줄과, 문장으로 끝나거나 충분히 긴 줄만 남기고 같은 줄은 한 번만 쓴다.
    """
    kept, labels, seen = [], [], set()
    for raw in content.split("\n"):
        line = raw.strip()
        if not line or line in seen:
            continue
        seen.add(line)
        if line.startswith("|"):  # 표의 한 줄. 구분 줄은 버리고, 칸은 가운뎃점으로 잇는다
            cells = list(dict.fromkeys(c.strip() for c in line.strip("|").split("|") if c.strip()))
            if cells and not all(set(c) <= set("-: ") for c in cells):
                kept.append(" · ".join(cells))
        elif line.startswith("#"):
            kept.append(line.lstrip("#").strip())
        elif len(line) >= 16 or line.endswith((".", "다", "요", "?", "!", ":")) and len(line) >= 10:
            kept.append(line)
        else:
            labels.append(line)
    text = "\n".join(k for k in kept if k) or " · ".join(labels)
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _cited(answer: str, documents: list[dict]) -> list[dict]:
    """답에 실제로 쓰인 [근거 n] 만 골라 화면에 보여 줄 모양으로 만든다."""
    by_n = {d["n"]: d for d in documents}
    seen, out = set(), []
    for n in (int(x) for x in _CITE.findall(answer)):
        if n in by_n and n not in seen:
            seen.add(n)
            d = by_n[n]
            out.append({"n": n, "chunk_id": d["chunk_id"], "day": d["day"], "title": d["title"],
                        "page": d["page"], "excerpt": clean_excerpt(d["content"])})
    return out


def make_nodes(models, settings, pool, retrieve_fn, fetch_day_fn, web_fn=None):
    async def classify(state: GraphState) -> dict:
        question = _last_question(state)
        fresh = {"documents": [], "picked": [], "cited": [], "web_sources": [], "answer": "",
                 "grounded": False, "missing": False, "retry_count": 0, "top_similarity": 0.0}
        try:
            c = await models.decision.with_structured_output(Classification).ainvoke(
                _history(state, CLASSIFY_SYSTEM)
            )
            return {**fresh, "route": c.route, "day": c.day, "query": c.query.strip() or question}
        except Exception as e:
            # 분류가 실패하면 가장 흔한 경로로 보낸다
            log.warning("질문 분류 실패: %s", type(e).__name__)
            return {**fresh, "route": "lecture_qa", "day": None, "query": question}

    async def day_summary(state: GraphState) -> dict:
        day = state.get("day")
        async with pool.connection() as conn:
            docs = await fetch_day_fn(conn, day) if day is not None else []
        if not docs:
            label = f"{day}일차" if day is not None else "해당 일차"
            return {"documents": [], "answer": f"{label} 강의자료가 없습니다.", "grounded": True}
        return {"documents": _numbered(docs)}

    async def search(state: GraphState) -> dict:
        r = await retrieve_fn(pool, state["query"], state.get("day"), models, settings)
        return {"documents": _numbered(r.docs), "picked": [d.chunk_id for d in r.cited],
                "top_similarity": r.top_similarity}

    async def verify(text: str, documents: list[dict]) -> tuple[bool, bool]:
        """답이 근거로 뒷받침되는지(grounded)와, 답이 일부를 못 찾았다고 했는지(missing)를 돌려준다."""
        try:
            g = await models.decision.with_structured_output(GroundCheck).ainvoke(
                [("system", GROUND_CHECK_SYSTEM),
                 ("human", f"{format_evidence(documents)}\n\n[답변]\n{text}")]
            )
            # 근거에 없는 문장을 짚지 못한 탈락은 탈락으로 치지 않는다(이유는 "문제없음"인데 판정만 false 인 경우가 있었다)
            return g.grounded or not g.unsupported.strip(), g.missing
        except Exception as e:
            log.warning("근거 검증 실패: %s", type(e).__name__)
            return True, False  # 검수 호출이 실패하면 답을 버리지 않는다(답 프롬프트가 이미 근거로 제한한다)

    async def web(state: GraphState) -> dict:
        """보완 단계. 이미 찾은 강의 근거를 넘겨주고, 모자란 부분은 강의 재검색과 웹 검색으로 채운다."""
        nothing = {"route": "web", "answer": NO_EVIDENCE, "grounded": True, "documents": [], "web_sources": []}
        # 강의 근거로 일부를 이미 답했다면, 보완에 실패해도 그 답은 지우지 않는다
        partial = state.get("grounded") and state.get("answer") and state.get("answer") != NO_EVIDENCE
        failed = {"route": state.get("route", "lecture_qa")} if partial else nothing
        if web_fn is None:
            return failed
        try:
            found = await web_fn(state["query"], state.get("documents") or [])
        except Exception as e:  # 검색 실패, 시간 초과, 반복 한도 초과
            log.error("웹 보완 실패: %s", type(e).__name__)
            return failed
        text = found.text.strip()
        docs = found.lecture_docs or []
        from_lecture = bool(_cited(text, docs))
        if not text or not (found.sources or from_lecture):
            return failed  # 강의 근거도 웹 출처도 붙지 않은 답은 쓰지 않는다
        if not found.sources:  # 강의자료만으로 답했다. 강의 답으로 보여 주므로 같은 근거 검증을 거친다
            if not (await verify(text, docs))[0]:
                return failed
            return {"route": "lecture_qa", "answer": text, "grounded": True, "documents": docs, "web_sources": []}
        notice = MIXED_NOTICE if from_lecture else WEB_NOTICE
        return {"route": "web", "answer": f"{notice}\n\n{text}", "grounded": True, "documents": docs,
                "web_sources": found.sources}

    async def answer(state: GraphState) -> dict:
        system = SUMMARY_SYSTEM if state.get("route") == "day_summary" else ANSWER_SYSTEM
        human = f"{format_evidence(state['documents'])}\n\n질문: {state['query']}"
        if state.get("retry_count", 0) > 0:
            human += RETRY_NOTE
        reply = await models.answer.ainvoke([("system", system), ("human", human)])
        return {"answer": _text(reply).strip()}

    async def ground_check(state: GraphState) -> dict:
        text = state["answer"]
        if text == NO_EVIDENCE:
            return {"grounded": True}
        grounded, missing = await verify(text, state["documents"])
        if grounded:
            return {"grounded": True, "missing": missing}
        return {"grounded": False, "retry_count": state.get("retry_count", 0) + 1}

    async def short_reply(state: GraphState) -> dict:
        try:
            reply = await models.decision.ainvoke(_history(state, SHORT_REPLY_SYSTEM))
            text = _text(reply).strip()
        except Exception:
            text = ""
        return {"answer": text or "안녕하세요. 강의 내용을 질문해 보세요.", "grounded": True}

    async def finalize(state: GraphState) -> dict:
        text = state.get("answer") or NO_EVIDENCE
        if not state.get("grounded", False):
            text = NO_EVIDENCE  # 다시 써도 근거를 벗어나면 정해 둔 문장으로 답한다
        cited = [] if text == NO_EVIDENCE else _cited(text, state.get("documents") or [])
        out = {"answer": text, "cited": cited, "messages": [AIMessage(content=text)]}

        total = len(state["messages"]) + 1
        if total > CONDENSE_AFTER and total % RECENT == 0:
            try:
                older = state["messages"][:-RECENT]
                reply = await models.decision.ainvoke(
                    [("system", CONDENSE_SYSTEM),
                     ("human", f"[지금까지의 요약]\n{state.get('summary') or '(없음)'}\n\n[대화]\n"
                               + "\n".join(f"{m.type}: {_text(m)[:500]}" for m in older[-RECENT * 2:]))]
                )
                out["summary"] = _text(reply).strip()
            except Exception:
                pass
        return out

    return {"classify": classify, "day_summary": day_summary, "search": search, "web": web,
            "answer": answer, "ground_check": ground_check, "short_reply": short_reply,
            "finalize": finalize}
