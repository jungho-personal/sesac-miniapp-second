"""그래프 조립. 다음 단계는 모델이 아니라 Edge 가 정한다.

START → classify ┬ day_summary ─(자료 있음)→ answer
                 ├ search ─(근거 충분)→ answer
                 │        └(부족)→ web ──────────────┐
                 └ short_reply ──────────────────────┤
        answer → ground_check ─(통과)→ finalize → END
                      ├(실패, 1회까지)→ answer
                      └(강의 질문인데 근거로 답하지 못함)→ web
"""

from typing import AsyncIterator

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph

from app.graph.nodes import make_nodes
from app.rag.prompts import NO_EVIDENCE
from app.graph.state import GraphState
from app.rag.search import fetch_day, retrieve

MAX_RETRY = 1  # 근거 확인에 실패했을 때 답을 다시 쓰는 횟수


def build_graph(models, settings, pool, checkpointer, retrieve_fn=None, fetch_day_fn=None, web_fn=None):
    nodes = make_nodes(models, settings, pool, retrieve_fn or retrieve, fetch_day_fn or fetch_day, web_fn)
    g = StateGraph(GraphState)
    for name, fn in nodes.items():
        g.add_node(name, fn)

    g.add_edge(START, "classify")
    g.add_conditional_edges(
        "classify",
        lambda s: s["route"],
        {"day_summary": "day_summary", "lecture_qa": "search", "other": "short_reply"},
    )
    g.add_conditional_edges(
        "day_summary", lambda s: "answer" if s.get("documents") else "finalize",
        {"answer": "answer", "finalize": "finalize"},
    )
    g.add_conditional_edges(
        "search",
        lambda s: "answer"
        if s.get("documents") and s.get("top_similarity", 0.0) >= settings.min_similarity
        else "web",
        {"answer": "answer", "web": "web"},
    )
    g.add_edge("answer", "ground_check")
    def after_check(s) -> str:
        retried_out = not s.get("grounded") and s.get("retry_count", 0) > MAX_RETRY
        if not s.get("grounded") and not retried_out:
            return "answer"
        # 강의 질문인데 근거만으로 다 답하지 못했으면 보완 단계로 넘긴다:
        # 근거 없음 / 일부를 찾을 수 없다고 밝힘 / 다시 써도 근거를 벗어남
        if s.get("route") == "lecture_qa" and (retried_out or s.get("missing") or s.get("answer") == NO_EVIDENCE):
            return "web"
        return "finalize"

    g.add_conditional_edges(
        "ground_check", after_check, {"finalize": "finalize", "answer": "answer", "web": "web"}
    )
    g.add_edge("web", "finalize")
    g.add_edge("short_reply", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)


async def stream_answer(graph, thread_id: str, question: str) -> AsyncIterator[dict]:
    """질문 하나를 그래프에 넣고 화면에 보낼 이벤트를 차례로 낸다.

    이벤트: {"type": "route", "route"} → {"type": "token", "text"}… ({"type": "reset"} 은 답을 다시 쓸 때)
            → {"type": "final", "answer", "cited", "web", "route"}
    """
    config = {"configurable": {"thread_id": thread_id}}
    streamed = ""
    staged = False
    last_answer = ""
    final: dict = {}
    route = ""
    async for mode, data in graph.astream(
        {"messages": [HumanMessage(question)]}, config, stream_mode=["updates", "messages"]
    ):
        if mode == "messages":
            chunk, meta = data
            if meta.get("langgraph_node") == "answer" and getattr(chunk, "content", ""):
                text = chunk.content if isinstance(chunk.content, str) else ""
                if text:
                    streamed += text
                    yield {"type": "token", "text": text}
            continue
        for node, update in data.items():
            if not isinstance(update, dict):
                continue
            if node == "classify":
                route = update.get("route", "")
                yield {"type": "route", "route": route}
            elif node == "web":
                route = update.get("route", route)
                yield {"type": "route", "route": route}
            elif node == "answer":
                last_answer = update.get("answer", "")
            elif node == "ground_check":
                grounded = update.get("grounded", True)
                refused = last_answer.strip() == NO_EVIDENCE
                if (not grounded or refused) and streamed:
                    streamed = ""
                    yield {"type": "reset"}  # 탈락한 답과 거절 문장은 화면에서 지운다
                # 다음이 보완 단계면 미리 알린다(오래 걸려서 화면이 진행 표시를 띄운다)
                to_web = refused or update.get("missing") or (not grounded and update.get("retry_count", 0) > MAX_RETRY)
                if route == "lecture_qa" and to_web:
                    staged = True
                    yield {"type": "stage", "stage": "web"}
            elif node == "finalize":
                final = update

    answer = final.get("answer", "")
    if staged or streamed.strip() != answer.strip():
        # 토큰으로 흘려보내지 못한 답(짧은 안내, 웹 답, 정해 둔 문장)은 한 번에 보낸다.
        # 보완 단계를 알렸으면 답이 그대로여도 다시 보내, 화면이 진행 표시를 지우게 한다.
        if staged or streamed:
            yield {"type": "reset"}
        yield {"type": "token", "text": answer}
    state = await graph.aget_state(config)
    yield {
        "type": "final",
        "answer": answer,
        "cited": final.get("cited", []),
        "web": state.values.get("web_sources", []),
        "route": route or state.values.get("route", ""),
    }
